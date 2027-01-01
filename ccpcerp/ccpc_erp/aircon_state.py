"""Pure time-based aircon cleaning rules; no database or permission changes.

Building and room are physical locations, not accounting departments.
Department remains required for the existing Equipment Registry; it is not a report grouping.
Caller must independently admit exact company/building and equipment access.
"""
from datetime import timedelta
from ccpcerp.ccpc_erp.pm_state import day, text, optional_text, integer, digest
from ccpcerp.ccpc_erp.pm_recurrence import MODES, due_on, next_after_completion


def schedule_key(equipment):
    return "AC-S-" + digest(text(equipment, "aircon equipment"))


def initial_state(*, equipment, company, building, department, room=None,
                  first_due, earliest_completion, interval_count, interval_unit,
                  recurrence_mode):
    first, earliest = day(first_due), day(earliest_completion)
    integer(interval_count, "interval", 1)
    if earliest > first or recurrence_mode not in MODES:
        raise ValueError("Invalid initial recurrence")
    due_on(first, interval_count, interval_unit, 1)
    return dict(schedule_key=schedule_key(equipment), equipment=equipment,
                company=text(company, "company"), building=text(building, "building"),
                room=optional_text(room, "room") or None,
                department=text(department, "department"),
                first_due=first, earliest_completion=earliest,
                interval_count=interval_count, interval_unit=interval_unit,
                recurrence_mode=recurrence_mode, recurrence_anchor=first,
                recurrence_cycle=0, occurrence_sequence=1, revision=1,
                last_completion=None, next_due=first, status="Active")


def transition(schedule, *, expected_sequence, expected_revision, expected_due,
               completed_on, today):
    seq = integer(schedule["occurrence_sequence"], "sequence", 1)
    rev = integer(schedule["revision"], "revision", 1)
    cycle = integer(schedule["recurrence_cycle"], "cycle")
    key = schedule_key(schedule["equipment"])
    if (schedule["schedule_key"] != key or schedule["status"] != "Active"
            or seq != integer(expected_sequence, "expected sequence", 1)
            or rev != integer(expected_revision, "expected revision", 1)
            or day(schedule["next_due"]) != day(expected_due)):
        raise ValueError("Inactive or stale aircon cleaning occurrence")
    actual = day(completed_on)
    earliest = day(schedule["earliest_completion"])
    if schedule.get("last_completion"):
        earliest = max(earliest, day(schedule["last_completion"]) + timedelta(days=1))
    next_due = next_after_completion(
        mode=schedule["recurrence_mode"], anchor=day(schedule["recurrence_anchor"]),
        interval=schedule["interval_count"], unit=schedule["interval_unit"],
        cycle=cycle, current_due=day(schedule["next_due"]), completed_on=actual,
        today=day(today), not_before=earliest)
    fixed = schedule["recurrence_mode"] == "Fixed Anchor"
    evidence = dict(occurrence_key="AC-O-" + digest(key, seq),
                    original_due=day(expected_due), completed_on=actual,
                    next_due_at_completion=next_due)
    # Location snapshots are supplied by the admitted persistence service;
    # no relocation is permitted by a completion request.
    updates = dict(next_due=next_due, last_completion=actual,
                   occurrence_sequence=integer(seq+1, "next sequence", 1),
                   recurrence_anchor=day(schedule["recurrence_anchor"]) if fixed else next_due,
                   recurrence_cycle=integer(cycle+1, "next cycle") if fixed else 0)
    return evidence, updates


def due_groups(rows, *, company, through, buildings, room=None):
    """Group an already authorized inventory by building, then room.

    buildings is the caller-admitted exact set; no default cross-building
    grant. This pure function is not an authorization boundary.
    """
    company = text(company, "company")
    end = day(through)
    if type(buildings) not in (list, tuple) or not buildings:
        raise ValueError("Explicit building scope required")
    allowed = {text(v, "building") for v in buildings}
    room = optional_text(room, "room") or None
    groups, seen = {}, set()
    for row in rows:
        if row["company"] != company or row["building"] not in allowed:
            raise ValueError("Aircon worklist outside admitted scope")
        text(row["department"], "department")
        if row["schedule_key"] != schedule_key(row["equipment"]) or row["equipment"] in seen:
            raise ValueError("Invalid or duplicate aircon identity")
        seen.add(row["equipment"])
        if row["status"] != "Active" or day(row["next_due"]) > end:
            continue
        if room is not None and row.get("room") != room:
            continue
        groups.setdefault(row["building"], []).append(dict(row))
    return [(building, sorted(group, key=lambda r: (
        r.get("room") or "", day(r["next_due"]), r["equipment"])))
        for building, group in sorted(groups.items())]
