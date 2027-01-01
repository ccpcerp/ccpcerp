"""Pure time-based aircon cleaning rules; no database or permission changes.

Use the existing Equipment Registry physical_location value as the group.
Room is optional additional detail, not a separate required location master.
Department remains required for the existing Equipment Registry; it is not a report grouping.
Caller must independently admit exact company/location and equipment access.
"""
from datetime import timedelta
from ccpcerp.ccpc_erp.pm_state import day, text, optional_text, integer, digest
from ccpcerp.ccpc_erp.pm_recurrence import MODES, due_on, next_after_completion


def schedule_key(equipment):
    return "AC-S-" + digest(text(equipment, "aircon equipment"))


def initial_state(*, equipment, company, physical_location, department, room=None,
                  first_due, earliest_completion, interval_count, interval_unit,
                  recurrence_mode):
    first, earliest = day(first_due), day(earliest_completion)
    integer(interval_count, "interval", 1)
    if earliest > first or recurrence_mode not in MODES:
        raise ValueError("Invalid initial recurrence")
    due_on(first, interval_count, interval_unit, 1)
    return dict(schedule_key=schedule_key(equipment), equipment=equipment,
                company=text(company, "company"), physical_location=text(physical_location, "physical location"),
                room=optional_text(room, "room") or None,
                department=text(department, "department"),
                first_due=first, earliest_completion=earliest,
                interval_count=interval_count, interval_unit=interval_unit,
                recurrence_mode=recurrence_mode, recurrence_anchor=first,
                recurrence_cycle=0, occurrence_sequence=1, revision=1,
                last_completion=None, next_due=first, status="Active")


def registry_state(registry, *, first_due, earliest_completion, interval_count,
                   interval_unit, recurrence_mode, room=None):
    """Build state from the admitted Equipment Registry snapshot, not user location text.

    The future native service must lock the actual registry record, check
    permissions and exact company/department/location scope before calling.
    """
    name = text(registry["name"], "equipment")
    if registry["equipment_number"] != name or registry["status"] != "Active":
        raise ValueError("Invalid or inactive Equipment Registry identity")
    return initial_state(equipment=name, company=registry["company"],
                         department=registry["department"],
                         physical_location=registry["physical_location"], room=room,
                         first_due=first_due, earliest_completion=earliest_completion,
                         interval_count=interval_count, interval_unit=interval_unit,
                         recurrence_mode=recurrence_mode)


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


def due_groups(rows, *, company, through, locations, room=None):
    """Group an already authorized inventory by exact physical location, then room.

    locations is the caller-admitted exact set; no default cross-location
    grant. This pure function is not an authorization boundary.
    """
    company = text(company, "company")
    end = day(through)
    if type(locations) not in (list, tuple) or not locations:
        raise ValueError("Explicit physical location scope required")
    allowed = {text(v, "physical location") for v in locations}
    room = optional_text(room, "room") or None
    groups, seen = {}, set()
    for row in rows:
        if row["company"] != company or row["physical_location"] not in allowed:
            raise ValueError("Aircon worklist outside admitted scope")
        text(row["department"], "department")
        if row["schedule_key"] != schedule_key(row["equipment"]) or row["equipment"] in seen:
            raise ValueError("Invalid or duplicate aircon identity")
        seen.add(row["equipment"])
        if row["status"] != "Active" or day(row["next_due"]) > end:
            continue
        if room is not None and row.get("room") != room:
            continue
        groups.setdefault(row["physical_location"], []).append(dict(row))
    return [(physical_location, sorted(group, key=lambda r: (
        r.get("room") or "", day(r["next_due"]), r["equipment"])))
        for physical_location, group in sorted(groups.items())]


def validate_selection(rows):
    """Explicit selected units only; no quantity, actor or location override."""
    from ccpcerp.ccpc_erp import pm_state as state
    if type(rows) is not list or not 1 <= len(rows) <= state.MAX_BATCH:
        raise ValueError("Select 1 to 200 completed aircon units")
    required = {"schedule", "sequence", "revision", "due", "completed_on"}
    for row in rows:
        if type(row) is not dict or not required <= row.keys() or row.keys()-required-{"remarks"}:
            raise ValueError("Invalid aircon completion row")
    selected = state.validate_selection(rows)
    if any(not r["schedule"].startswith("AC-S-") or len(r["schedule"]) != 69
           or any(c not in "0123456789abcdef" for c in r["schedule"][5:]) for r in selected):
        raise ValueError("Invalid aircon schedule identity")
    return selected
