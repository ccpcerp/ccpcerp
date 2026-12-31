"""Pure calendar recurrence for routine equipment PM; no I/O or side effects.

Dates are plant-local calendar dates, supplied by the authorized caller.
Fixed schedules preserve the first due-date anchor and never silently skip
a cycle. A completion-based schedule advances from the actual work date.
Persistence, authorization, occurrence locking and audit are caller duties.
"""
from calendar import monthrange
from datetime import date, timedelta

UNITS = ("Days", "Weeks", "Months", "Years")
MODES = ("Fixed Anchor", "Completion Based")
CATEGORIES = ("Greasing", "Change Oil", "Motor Greasing")


def _date(value, label):
    if type(value) is not date:
        raise ValueError(f"{label} must be a calendar date")
    return value


def _integer(value, label, minimum):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{label} must be an integer >= {minimum}")
    return value


def due_on(anchor, interval, unit, cycle=0):
    """Return the exact due date for a zero-based cycle from its anchor.

    Month/year arithmetic clamps to the target month's last valid day.
    Always use the original anchor for fixed schedules, avoiding drift
    after February or other shorter months. An explicitly chosen last-day
    anchor is not an implicit end-of-month rule (e.g. April 30 -> May 30).
    """
    _date(anchor, "anchor")
    _integer(interval, "interval", 1)
    _integer(cycle, "cycle", 0)
    if unit not in UNITS:
        raise ValueError("Unsupported interval unit")
    count = interval * cycle
    try:
        if unit in ("Days", "Weeks"):
            return anchor + timedelta(days=count * (7 if unit == "Weeks" else 1))
        offset = count * (12 if unit == "Years" else 1)
        year, month0 = divmod((anchor.year - 1) * 12 + anchor.month - 1 + offset, 12)
        year += 1
        if not 1 <= year <= 9999:
            raise ValueError("Due date outside supported calendar")
        month = month0 + 1
        return date(year, month, min(anchor.day, monthrange(year, month)[1]))
    except OverflowError as exc:
        raise ValueError("Due date outside supported calendar") from exc


def next_after_completion(*, mode, anchor, interval, unit, cycle,
                          current_due, completed_on, today, not_before):
    """Return next due date after one actual, authorized completion.

    The caller must provide the stored schedule anchor/cycle, due date,
    trusted plant-local today and earliest allowed completion date.
    For completion-based schedules the anchor is the current due date and
    cycle is zero; the caller stores the returned next due as the new anchor.
    For fixed schedules the caller retains anchor and increments cycle by one.
    Late fixed-cycle completion may leave the next cycle overdue. No skipped
    work is inferred, and early completion does not move a fixed anchor.
    """
    for value, label in ((current_due, "current due"), (completed_on, "completion"),
                         (today, "today"), (not_before, "earliest completion")):
        _date(value, label)
    if mode not in MODES:
        raise ValueError("Unsupported recurrence mode")
    if not not_before <= completed_on <= today:
        raise ValueError("Completion date outside allowed range")
    if due_on(anchor, interval, unit, cycle) != current_due:
        raise ValueError("Stored due date does not match schedule")
    if mode == "Fixed Anchor":
        return due_on(anchor, interval, unit, cycle + 1)
    if cycle != 0 or anchor != current_due:
        raise ValueError("Completion-based schedule requires current due anchor")
    return due_on(completed_on, interval, unit, 1)


def is_actionable(*, category, selected_category, due, through, start=None,
                  include_overdue=True, completed=False, active=True):
    """Pure report membership; scope, identity and permissions are external.

    An unfinished overdue occurrence survives a new report start date.
    Completed or inactive tasks and different categories never match.
    No occurrence generation, completion or database mutation occurs here.
    """
    if category not in CATEGORIES or selected_category not in CATEGORIES:
        raise ValueError("Unsupported lubrication category")
    _date(due, "due")
    _date(through, "through")
    if start is not None:
        _date(start, "start")
        if start > through:
            raise ValueError("Invalid date range")
    for flag in (include_overdue, completed, active):
        if type(flag) is not bool:
            raise ValueError("Expected boolean flag")
    return (active and not completed and category == selected_category
            and due <= through
            and (include_overdue or start is None or due >= start))
