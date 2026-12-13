"""FastAPI app for shiftscrape — single-user PWA + scrape orchestration.

Public routes:
- GET  /healthz                public liveness probe (no DB call)
- GET  /login,  POST /login    password gate (single APP_PASSWORD env)
- POST /logout                 clear auth cookie
- GET  /manifest.json          PWA manifest
- GET  /service-worker.js      PWA service worker (Cache-Control: no-cache)

Authed routes (cookie OR `Authorization: Bearer <APP_PASSWORD>`):
- GET  /                       PWA shell; latest scrape grouped by week
- POST /run                    kick off a background scrape, return 202
- GET  /status                 latest run as JSON

Auth: HMAC-SHA256(APP_PASSWORD, "ss-auth-v1") stored as cookie. Cookie auto-
invalidates if APP_PASSWORD changes. Bearer header accepted for cron pings.
"""
import hashlib
import hmac
import logging
import re
import secrets
from contextlib import asynccontextmanager
from itertools import groupby
from pathlib import Path
from typing import Annotated, Any, Dict, List, Optional

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Form,
    Header,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import config
from app import db
from app.diff import diff_shifts
from scraper.render import _parse_shift_cell  # noqa: F401 — kept for parity
from scraper.runner import run_scrape

logger = logging.getLogger("shiftscrape")

BASE_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

_HOURS_RE = re.compile(r"(\d+\.?\d*)\s*hr", re.IGNORECASE)

AUTH_COOKIE = "ss_auth"
COOKIE_MAX_AGE = 60 * 60 * 24 * 90  # 90 days
_AUTH_TAG = b"ss-auth-v1"


# ---------------------------------------------------------------------------
# Auth helpers
# ---------------------------------------------------------------------------

def _expected_token() -> str:
    if not config.APP_PASSWORD:
        raise RuntimeError("APP_PASSWORD is not set")
    return hmac.new(
        config.APP_PASSWORD.encode("utf-8"), _AUTH_TAG, hashlib.sha256
    ).hexdigest()


def _is_authed(cookie_value: Optional[str], bearer_value: Optional[str]) -> bool:
    expected = _expected_token()
    if cookie_value and secrets.compare_digest(cookie_value, expected):
        return True
    if bearer_value and config.APP_PASSWORD and secrets.compare_digest(
        bearer_value, config.APP_PASSWORD
    ):
        return True
    return False


def require_auth(
    request: Request,
    authorization: Annotated[Optional[str], Header(alias="Authorization")] = None,
) -> None:
    """Cookie or Bearer. 303 → /login on failure."""
    cookie = request.cookies.get(AUTH_COOKIE)
    bearer = None
    if authorization and authorization.startswith("Bearer "):
        bearer = authorization[len("Bearer "):]
    if _is_authed(cookie, bearer):
        return
    next_url = request.url.path
    if request.url.query:
        next_url += "?" + request.url.query
    raise HTTPException(
        status_code=status.HTTP_303_SEE_OTHER,
        detail="Not authenticated",
        headers={"Location": f"/login?next={next_url}"},
    )


def _safe_next(next_url: Optional[str]) -> str:
    if not next_url:
        return "/"
    if not next_url.startswith("/") or next_url.startswith("//"):
        return "/"
    return next_url


# ---------------------------------------------------------------------------
# Scrape orchestration
# ---------------------------------------------------------------------------

def _extract_hours(raw: Optional[str]) -> Optional[float]:
    if not raw:
        return None
    matches = _HOURS_RE.findall(raw)
    if not matches:
        return None
    try:
        return float(matches[-1])
    except (TypeError, ValueError):
        return None


def _build_shift_rows(schedule_data: Dict[str, Any]) -> List[db.ShiftRow]:
    rows: List[db.ShiftRow] = []
    weeks = schedule_data.get("weeks") or []
    for week_index, week in enumerate(weeks, 1):
        if not week:
            continue
        week_dates = week.get("week_dates") or []
        scheduled_hours = week.get("scheduled_hours") or []
        for date, raw in zip(week_dates, scheduled_hours):
            day_label = (date.split()[0] if date else "")
            shift_time = _parse_shift_cell(raw or "") or None
            hours = _extract_hours(raw)
            rows.append(
                db.ShiftRow(
                    week_index=week_index,
                    week_date=date,
                    day_label=day_label,
                    raw_cell=raw,
                    shift_time=shift_time,
                    hours=hours,
                )
            )
    return rows


def _set_step(step: str) -> None:
    try:
        db.set_state("scrape_step", step)
    except Exception:
        logger.exception("Failed to write scrape_step=%s", step)


def _do_scrape(run_id: int) -> None:
    """Run scrape. Never raises. Writes runs/shifts rows + step kv."""
    try:
        if not config.TM_ID or not config.TM_PASSWORD:
            _set_step("error")
            db.finish_run(run_id, status="error", changed=False, error="TM_ID/TM_PASSWORD not set")
            logger.error("TM_ID or TM_PASSWORD missing")
            return

        _set_step("starting")
        prev_shifts = db.latest_successful_shifts()
        result = run_scrape(
            config.TM_ID, config.TM_PASSWORD, config.STORE_ID, on_step=_set_step
        )
        if not result.success:
            _set_step("error")
            db.finish_run(
                run_id,
                status="error",
                changed=False,
                error=result.error or "Unknown error",
            )
            logger.error("Scrape failed run_id=%s err=%s", run_id, result.error)
            return

        _set_step("saving")
        shifts = _build_shift_rows(result.schedule_data or {})
        db.insert_shifts(run_id, shifts)

        diff = diff_shifts(prev_shifts, shifts)
        db.set_state("last_diff_summary", diff.summary())
        db.finish_run(run_id, status="success", changed=diff.is_changed)
        _set_step("done")
        logger.info("Scrape success run_id=%s changed=%s", run_id, diff.is_changed)
    except Exception as e:  # noqa: BLE001
        logger.exception("Scrape crashed run_id=%s", run_id)
        _set_step("error")
        try:
            db.finish_run(
                run_id,
                status="error",
                changed=False,
                error=f"{type(e).__name__}: {e}",
            )
        except Exception:
            logger.exception("Failed to mark run as errored run_id=%s", run_id)


# ---------------------------------------------------------------------------
# Lifespan + app
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(levelname)s %(name)s %(message)s",
    )
    db.init_pool()
    db.init_schema()
    logger.info("App started")
    try:
        yield
    finally:
        db.close_pool()
        logger.info("App stopped")


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Public routes
# ---------------------------------------------------------------------------

@app.get("/healthz")
def healthz() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.get("/manifest.json")
def manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
    )


@app.get("/service-worker.js")
def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


# ---------------------------------------------------------------------------
# Auth pages
# ---------------------------------------------------------------------------

@app.get("/login", response_class=HTMLResponse)
def get_login(
    request: Request,
    next: Optional[str] = None,
    error: Optional[str] = None,
) -> Any:
    cookie = request.cookies.get(AUTH_COOKIE)
    if _is_authed(cookie, None):
        return RedirectResponse(url=_safe_next(next), status_code=302)
    return templates.TemplateResponse(
        "login.html",
        {"request": request, "error": error, "next": _safe_next(next)},
    )


@app.post("/login")
def post_login(
    request: Request,
    password: Annotated[str, Form()],
    next: Annotated[Optional[str], Form()] = None,
) -> Any:
    if not config.APP_PASSWORD:
        logger.error("APP_PASSWORD not set")
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Server not configured.", "next": _safe_next(next)},
            status_code=500,
        )
    if not secrets.compare_digest(password or "", config.APP_PASSWORD):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Wrong password.", "next": _safe_next(next)},
            status_code=400,
        )
    response = RedirectResponse(url=_safe_next(next), status_code=303)
    response.set_cookie(
        key=AUTH_COOKIE,
        value=_expected_token(),
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


@app.post("/logout")
def post_logout() -> RedirectResponse:
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key=AUTH_COOKIE, path="/")
    return response


# ---------------------------------------------------------------------------
# Authed routes
# ---------------------------------------------------------------------------

_DAY_RE = re.compile(r"\b(Sun|Mon|Tue|Wed|Thu|Fri|Sat)\w*\b", re.IGNORECASE)
_NUM_RE = re.compile(r"\b(\d{1,2})\b")
_MONTH_RE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\b", re.IGNORECASE
)
_DAY_FULL = {
    "sun": "Sunday", "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday",
    "thu": "Thursday", "fri": "Friday", "sat": "Saturday",
}


def _parse_date(raw: Optional[str]) -> Dict[str, Optional[str]]:
    """Pull day name (Sun/Mon/…), day number (1-31), month abbrev from raw scraped header."""
    if not raw:
        return {"day_name": None, "day_num": None, "month": None, "is_sunday": False}
    day_m = _DAY_RE.search(raw)
    num_m = _NUM_RE.search(raw)
    mon_m = _MONTH_RE.search(raw)
    day_abbr = day_m.group(1).title()[:3] if day_m else None
    return {
        "day_name": day_abbr,
        "day_full": _DAY_FULL.get(day_abbr.lower()) if day_abbr else None,
        "day_num": num_m.group(1) if num_m else None,
        "month": mon_m.group(1).title()[:3] if mon_m else None,
        "is_sunday": (day_abbr == "Sun") if day_abbr else False,
    }


def _calc_week_pay(reg_hours: float, sun_hours: float) -> float:
    """Estimate weekly take-home pay (Save-On-Foods AB, UFCW 401).

    Hours already net of unpaid 30-min breaks per scraper. Deductions: union
    dues (flat $6.25 + $0.10/hr), CPP (5.95% on gross above $67.31), EI (1.63%).
    """
    total_hrs = reg_hours + sun_hours
    if total_hrs == 0:
        return 0.0
    gross = total_hrs * config.HOURLY_WAGE + sun_hours * config.SUNDAY_PREMIUM
    union = 6.25 + 0.10 * total_hrs
    cpp = max(0.0, (gross - 67.31) * 0.0595)
    ei = gross * 0.0163
    return gross - union - cpp - ei


def _build_week_summary(shifts: List[db.ShiftRow]) -> Dict[str, Any]:
    """Annotate each shift with parsed date + compute week totals."""
    rows: List[Dict[str, Any]] = []
    reg_hours = 0.0
    sun_hours = 0.0
    months_seen: List[str] = []
    first_num: Optional[str] = None
    last_num: Optional[str] = None

    for s in shifts:
        parsed = _parse_date(s.week_date)
        hours = float(s.hours) if s.hours else 0.0
        if hours > 0:
            if parsed["is_sunday"]:
                sun_hours += hours
            else:
                reg_hours += hours
        if parsed["month"] and parsed["month"] not in months_seen:
            months_seen.append(parsed["month"])
        if parsed["day_num"]:
            if first_num is None:
                first_num = parsed["day_num"]
            last_num = parsed["day_num"]
        rows.append({
            "day_name": parsed["day_name"] or "",
            "day_full": parsed["day_full"] or "",
            "day_num": parsed["day_num"] or "",
            "month": parsed["month"] or "",
            "is_sunday": parsed["is_sunday"],
            "shift_time": s.shift_time,
            "hours": float(s.hours) if s.hours is not None else None,
            "raw_cell": s.raw_cell,
        })

    total_hours = reg_hours + sun_hours
    pay = _calc_week_pay(reg_hours, sun_hours)

    if months_seen and first_num and last_num:
        if len(months_seen) == 1:
            date_range = f"{months_seen[0]} {first_num} – {last_num}"
        else:
            date_range = f"{months_seen[0]} {first_num} – {months_seen[-1]} {last_num}"
    elif first_num and last_num:
        date_range = f"{first_num} – {last_num}"
    else:
        date_range = ""

    return {
        "rows": rows,
        "total_hours": total_hours,
        "pay": pay,
        "date_range": date_range,
        "months": months_seen,
    }


@app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_auth)])
def index(request: Request) -> Any:
    shifts = db.latest_successful_shifts()

    weeks: List[Dict[str, Any]] = []
    grand_hours = 0.0
    grand_pay = 0.0
    for week_index, group in groupby(shifts, key=lambda s: s.week_index):
        week_shifts = list(group)
        summary = _build_week_summary(week_shifts)
        weeks.append({
            "week_index": week_index,
            **summary,
        })
        grand_hours += summary["total_hours"]
        grand_pay += summary["pay"]

    change_summary = db.get_state("last_diff_summary") or ""

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "weeks": weeks,
            "summary": change_summary,
            "has_data": bool(shifts),
            "grand_hours": grand_hours,
            "grand_pay": grand_pay,
            "hourly_wage": config.HOURLY_WAGE,
        },
    )


@app.post("/run", status_code=202, dependencies=[Depends(require_auth)])
def trigger_run(background_tasks: BackgroundTasks) -> JSONResponse:
    run_id = db.start_run()
    background_tasks.add_task(_do_scrape, run_id)
    return JSONResponse(
        status_code=202,
        content={"run_id": run_id, "status": "started"},
    )


@app.get("/status", dependencies=[Depends(require_auth)])
def get_status() -> JSONResponse:
    row = db.latest_run()
    summary = db.get_state("last_diff_summary") or ""
    step = db.get_state("scrape_step") or "idle"

    if row is None:
        return JSONResponse(
            {
                "run_id": None,
                "status": "none",
                "started_at": None,
                "finished_at": None,
                "changed": False,
                "error": None,
                "summary": summary,
                "step": step,
            }
        )

    started_at = row["started_at"]
    finished_at = row["finished_at"]
    return JSONResponse(
        {
            "run_id": int(row["id"]),
            "status": row["status"],
            "started_at": started_at.isoformat() if started_at else None,
            "finished_at": finished_at.isoformat() if finished_at else None,
            "changed": bool(row["changed"]),
            "error": row["error"],
            "summary": summary,
            "step": step,
        }
    )
