"""Compare two shift sets and decide whether the schedule changed."""
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Set, Tuple

# A normalised key uniquely identifying a (week_date, shift_time, hours) tuple
# in a way that's resilient to whitespace / casing differences in scraped text.
ShiftKey = Tuple[str, str, float]


@dataclass
class DiffResult:
    added: List[ShiftKey] = field(default_factory=list)
    removed: List[ShiftKey] = field(default_factory=list)
    changed: List[Tuple[ShiftKey, ShiftKey]] = field(default_factory=list)
    # `changed` pairs: (prev, curr) where week_date matches but shift_time or hours differs.

    @property
    def is_changed(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    def summary(self) -> str:
        """Short human label, e.g. 'Schedule changed: +2 / -1' or 'No changes'."""
        if not self.is_changed:
            return "No changes"
        parts = []
        n_add = len(self.added) + len(self.changed)
        n_rem = len(self.removed) + len(self.changed)
        return f"Schedule changed: +{n_add} / -{n_rem}"


def _normalise_str(s: str | None) -> str:
    if not s:
        return ""
    # Collapse all whitespace, lowercase. Resilient to scraper text drift.
    return re.sub(r"\s+", " ", s).strip().lower()


def _normalise_hours(h: float | None) -> float:
    if h is None:
        return 0.0
    try:
        return round(float(h), 2)
    except (TypeError, ValueError):
        # Defensive: bad scraped data (e.g. unexpected str) shouldn't crash diff.
        return 0.0


def _key(shift) -> ShiftKey:
    """Build a normalised key tuple from anything with .week_date/.shift_time/.hours."""
    return (
        _normalise_str(shift.week_date),
        _normalise_str(shift.shift_time),
        _normalise_hours(shift.hours),
    )


def _is_day_off(time_str: str, hours: float) -> bool:
    """A day-off entry has no shift_time and zero hours."""
    return time_str == "" and hours == 0.0


def _group_by_date(shifts: Iterable) -> Dict[str, Set[Tuple[str, float]]]:
    """Group shift-like objects by normalised week_date.

    Value is a set of (normalised_time, normalised_hours) tuples for that date.
    Pure day-off entries (empty time + 0 hours) are dropped — a date that only
    has day-off entries will map to an empty set, which we want to treat as
    'no content for this date'.
    """
    by_date: Dict[str, Set[Tuple[str, float]]] = {}
    for s in shifts:
        date = _normalise_str(s.week_date)
        time_str = _normalise_str(s.shift_time)
        hours = _normalise_hours(s.hours)
        bucket = by_date.setdefault(date, set())
        if _is_day_off(time_str, hours):
            # Day off: don't add it as content. Still record the date key so
            # we know it was scraped (matters for the "in both sides" check).
            continue
        bucket.add((time_str, hours))
    return by_date


def diff_shifts(prev: Iterable, curr: Iterable) -> DiffResult:
    """Compute the diff between two iterables of shift-like objects.

    Algorithm:
      - Build sets of normalised keys for prev and curr.
      - Group by week_date so 'changed' (same date, different time/hours) is
        distinct from add/remove (date appears only in one side).
      - Added: a (date, time, hours) tuple in curr whose date does not appear in prev.
      - Removed: same logic, reversed.
      - Changed: same date appears in both, but (time, hours) tuple differs.

    First-ever run handling: caller should pass `prev=[]` and treat `is_changed=True`
    as "always email this one". That logic lives in the caller — this function
    just returns the structural diff.
    """
    prev_by_date = _group_by_date(prev)
    curr_by_date = _group_by_date(curr)

    result = DiffResult()

    all_dates = set(prev_by_date.keys()) | set(curr_by_date.keys())
    for date in all_dates:
        prev_entries = prev_by_date.get(date, set())
        curr_entries = curr_by_date.get(date, set())

        if prev_entries == curr_entries:
            # Identical (including both empty / day off on both sides).
            continue

        if not prev_entries and curr_entries:
            # Date had no real shifts in prev (missing or day-off), now has shifts.
            for (t, h) in sorted(curr_entries):
                result.added.append((date, t, h))
            continue

        if prev_entries and not curr_entries:
            # Date had shifts in prev, now empty / day off.
            for (t, h) in sorted(prev_entries):
                result.removed.append((date, t, h))
            continue

        # Both sides have content but they differ → treat as changed.
        # Pair them up deterministically by sorting; if counts mismatch, the
        # extras fall through to add/remove on the leftover side.
        only_prev = sorted(prev_entries - curr_entries)
        only_curr = sorted(curr_entries - prev_entries)

        pair_count = min(len(only_prev), len(only_curr))
        for i in range(pair_count):
            pt, ph = only_prev[i]
            ct, ch = only_curr[i]
            result.changed.append(((date, pt, ph), (date, ct, ch)))

        # Leftovers on either side are pure add/remove within a shared date.
        for (t, h) in only_prev[pair_count:]:
            result.removed.append((date, t, h))
        for (t, h) in only_curr[pair_count:]:
            result.added.append((date, t, h))

    # Deterministic ordering for stable summaries / tests.
    result.added.sort()
    result.removed.sort()
    result.changed.sort()
    return result


def should_email(prev: Iterable, curr: Iterable, *, first_ever: bool) -> Tuple[bool, DiffResult]:
    """Convenience: returns (decision_to_email, diff). Email iff first_ever or diff.is_changed."""
    diff = diff_shifts(prev, curr)
    return (first_ever or diff.is_changed, diff)
