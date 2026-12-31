"""Validated, side-effect-free state transitions for routine PM.

Only a separately authorized transactional caller may persist these values.
Current worklist identity is schedule key + monotonic sequence, not due date.
"""
from datetime import date, timedelta
from hashlib import sha256
import json
import math
import unicodedata

from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES, MODES, due_on, next_after_completion

MAX_BATCH = 200
MAX_SEQUENCE = 2_000_000_000


def text(value, label, limit=140):
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > limit:
        raise ValueError(f"Invalid {label}")
    if any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError(f"Invalid {label}")
    return value


def optional_text(value, label, limit=140):
    return "" if value in (None, "") else text(value, label, limit)


def day(value):
    if type(value) is date:
        return value
    if type(value) is not str:
        raise ValueError("Expected ISO calendar date")
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("Expected ISO calendar date")
    return result


def integer(value, label, minimum=0):
    if type(value) is not int or not minimum <= value <= MAX_SEQUENCE:
        raise ValueError(f"Invalid {label}")
    return value


def digest(*parts):
    return sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def schedule_key(equipment, category, point):
    if category not in CATEGORIES:
        raise ValueError("Unsupported category")
    point = text(point, "maintenance point")
    normalized = " ".join(unicodedata.normalize("NFKC", point).casefold().split())
    if not normalized:
        raise ValueError("Empty normalized maintenance point")
    return "PM-S-" + digest(text(equipment, "equipment"), category, normalized)


def occurrence_key(schedule, sequence):
    text(schedule, "schedule")
    integer(sequence, "occurrence sequence", 1)
    return "PM-O-" + digest(schedule, sequence)


def quantity(value, uom, *, positive=False):
    if value is None:
        if uom not in (None, ""):
            raise ValueError("Quantity UOM without quantity")
        return 0, 0.0, None
    if type(value) not in (int, float) or not 0 <= value <= 1_000_000 or not math.isfinite(value):
        raise ValueError("Invalid quantity")
    if (positive and value == 0) or round(value, 3) != value:
        raise ValueError("Quantity must fit three decimal places and approved range")
    return 1, float(value), text(uom, "quantity UOM")


def initial_state(*, equipment, category, maintenance_point, first_due, earliest_completion,
                  recurrence_mode, interval_count, interval_unit):
    first_due, earliest = day(first_due), day(earliest_completion)
    if earliest > first_due or recurrence_mode not in MODES:
        raise ValueError("Invalid initial recurrence")
    integer(interval_count, "interval", 1)
    # Check first future cycle is representable, not just the initial date.
    due_on(first_due, interval_count, interval_unit, 1)
    return dict(schedule_key=schedule_key(equipment, category, maintenance_point),
                first_due=first_due, earliest_completion=earliest,
                recurrence_mode=recurrence_mode, interval_count=interval_count,
                interval_unit=interval_unit, revision=1, recurrence_anchor=first_due,
                recurrence_cycle=0, occurrence_sequence=1, next_due=first_due,
                last_completion=None, status="Active")


def transition(schedule, *, expected_sequence, expected_revision, expected_due,
               completed_on, today):
    """A stale or repeated request cannot advance a newer cycle."""
    seq = integer(schedule["occurrence_sequence"], "stored sequence", 1)
    rev = integer(schedule["revision"], "stored revision", 1)
    cycle = integer(schedule["recurrence_cycle"], "stored recurrence cycle")
    if (schedule["status"] != "Active"
            or seq != integer(expected_sequence, "expected sequence", 1)
            or rev != integer(expected_revision, "expected revision", 1)
            or day(schedule["next_due"]) != day(expected_due)):
        raise ValueError("Inactive or stale maintenance occurrence")
    key = schedule_key(schedule["equipment"], schedule["category"], schedule["maintenance_point"])
    if key != schedule["schedule_key"]:
        raise ValueError("Schedule identity drift")
    actual = day(completed_on)
    earliest = day(schedule["earliest_completion"])
    if schedule.get("last_completion"):
        # Date-only records cannot prove two separate performances on the same day.
        earliest = max(earliest, day(schedule["last_completion"]) + timedelta(days=1))
    next_due = next_after_completion(
        mode=schedule["recurrence_mode"], anchor=day(schedule["recurrence_anchor"]),
        interval=schedule["interval_count"], unit=schedule["interval_unit"],
        cycle=cycle, current_due=day(schedule["next_due"]), completed_on=actual,
        today=day(today), not_before=earliest)
    fixed = schedule["recurrence_mode"] == "Fixed Anchor"
    updates = dict(next_due=next_due, last_completion=actual,
                   occurrence_sequence=integer(seq + 1, "next sequence", 1),
                   recurrence_anchor=day(schedule["recurrence_anchor"]) if fixed else next_due,
                   recurrence_cycle=integer(cycle + 1, "next cycle") if fixed else 0)
    return dict(occurrence_key=occurrence_key(key, seq), original_due=day(expected_due),
                completed_on=actual, next_due_at_completion=next_due), updates


def validate_selection(rows):
    """Strict explicit selected rows, one per schedule, bounded request."""
    if type(rows) is not list or not 1 <= len(rows) <= MAX_BATCH:
        raise ValueError("Select 1 to 200 completed activities")
    required = {"schedule", "sequence", "revision", "due", "completed_on"}
    optional = {"quantity", "uom", "remarks"}
    out = {}
    for row in rows:
        if type(row) is not dict or not required <= row.keys() or row.keys() - required - optional:
            raise ValueError("Invalid completion row")
        key = text(row["schedule"], "schedule")
        if key in out:
            raise ValueError("Repeated schedule in batch")
        quantity(row.get("quantity"), row.get("uom"))
        out[key] = dict(schedule=key, sequence=integer(row["sequence"], "sequence", 1),
                        revision=integer(row["revision"], "revision", 1),
                        due=day(row["due"]), completed_on=day(row["completed_on"]),
                        quantity=row.get("quantity"), uom=row.get("uom"),
                        remarks=optional_text(row.get("remarks"), "remarks", 2000))
    return [out[key] for key in sorted(out)]
