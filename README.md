# Shift Scraper

At my grocery store job I had to log into the employee portal every few days just to check my schedule, and I kept missing shift changes. So I made this. It logs in for me every morning, grabs my schedule, and shows it in a small web app on my phone with my hours and estimated pay.

## How it works

- A headless browser (Playwright) logs into the OWFG Team Member Portal and reads the ESS4 schedule
- Shifts are saved in Postgres and compared with the last run, so added, removed or changed shifts are caught
- A FastAPI web app (installable as a PWA) shows upcoming shifts, a weekly summary and estimated pay, including the Sunday premium
- A GitHub Actions cron calls `/run` every morning, so the app runs on its own

## Setup

1. Deploy it with Docker. `render.yaml` works with Render's free plan.
2. Set these environment variables:

   | Variable | What it is |
   | --- | --- |
   | `TM_ID` / `TM_PASSWORD` | your Team Member Portal login |
   | `STORE_ID` | your store number |
   | `APP_PASSWORD` | password for the web app (the cron uses it too) |
   | `DATABASE_URL` | a Postgres connection string (Neon's free tier works) |
   | `HOURLY_WAGE`, `SUNDAY_PREMIUM` | optional, for the pay estimate |

   Tables are created automatically on first start.
3. For the daily run, add `APP_PASSWORD` as a repo **secret** and `BASE_URL` (your deployed app's URL) as a repo **variable** in GitHub.

To run it locally, put the same values in a `.env` file, then:

```sh
pip install -r requirements.txt
playwright install chromium
uvicorn app.main:app --reload
```

## Note

A personal project, not affiliated with Overwaitea Food Group. Only use it with your own account.
