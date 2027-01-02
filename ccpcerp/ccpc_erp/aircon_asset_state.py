"""Operational-asset-backed aircon cleaning state, separate from installation position.

Pure rules only. The native caller must independently validate current Operational Asset,
Equipment Asset Assignment, position, permissions and locks. No financial
Asset creation, assignment writes or financial movements occur here.
"""
from datetime import datetime, time, timedelta
from ccpcerp.ccpc_erp import pm_state as state
from ccpcerp.ccpc_erp.pm_recurrence import MODES, due_on, next_after_completion


def schedule_key(operational_asset):
    return "AC-S-" + state.digest("Operational Asset", state.text(operational_asset, "operational_asset"))


def initial_state(*, operational_asset, company, first_due, earliest_completion,
                  interval_count, interval_unit, recurrence_mode):
    first, earliest = state.day(first_due), state.day(earliest_completion)
    state.integer(interval_count, "interval", 1)
    if earliest > first or recurrence_mode not in MODES:
        raise ValueError("Invalid initial recurrence")
    due_on(first, interval_count, interval_unit, 1)
    return dict(operational_asset=operational_asset, company=state.text(company, "company"),
                schedule_key=schedule_key(operational_asset), first_due=first,
                earliest_completion=earliest, interval_count=interval_count,
                interval_unit=interval_unit, recurrence_mode=recurrence_mode,
                recurrence_anchor=first, recurrence_cycle=0,
                occurrence_sequence=1, revision=1, next_due=first,
                last_completion=None, status="Active")


def local_time(value):
    # Assignment timestamps use the admitted plant-local naive database time.
    if type(value) is str:
        value = datetime.fromisoformat(value)
    if type(value) is not datetime or value.tzinfo is not None:
        raise ValueError("Expected plant-local assignment timestamp")
    return value


def installed_context(schedule, assignment, position, *, as_of):
    """Project a persistent unit schedule onto its current admitted assignment."""
    operational_asset = state.text(schedule["operational_asset"], "operational_asset")
    if schedule["schedule_key"] != schedule_key(operational_asset):
        raise ValueError("Aircon Operational Asset schedule identity drift")
    company = state.text(schedule["company"], "company")
    installed = local_time(assignment["installed_on"])
    removed = local_time(assignment["removed_on"]) if assignment.get("removed_on") else None
    now = local_time(as_of)
    equipment = state.text(position["name"], "equipment")
    if (assignment["operational_asset"] != operational_asset or assignment["equipment"] != equipment
            or position["equipment_number"] != equipment
            or assignment["company"] != company or position["company"] != company
            or position["status"] != "Active" or installed > now
            or (removed is not None and (removed <= installed or removed <= now))):
        raise ValueError("Aircon assignment is not current and exact")
    return dict(operational_asset=operational_asset, company=company, equipment=equipment,
                equipment_asset_assignment=state.text(assignment["name"], "assignment"),
                installed_on=installed, removed_on=removed,
                department=state.text(position["department"], "department"),
                physical_location=state.text(position["physical_location"], "physical location"),
                room=state.optional_text(position.get("aircon_room"), "aircon office / room") or None)


def worklist_row(schedule, assignment, position, *, as_of):
    context = installed_context(schedule, assignment, position, as_of=as_of)
    return dict(schedule, **context)


def complete(schedule, assignment, position, *, expected_assignment, expected_equipment,
             expected_sequence, expected_revision, expected_due, completed_on, as_of):
    """Reject a stale pre-swap sheet, even if a unit later returns to that position."""
    context = installed_context(schedule, assignment, position, as_of=as_of)
    if (state.text(expected_assignment, "assignment") != context["equipment_asset_assignment"]
            or state.text(expected_equipment, "equipment") != context["equipment"]):
        raise ValueError("Aircon installation changed; review the original paper record")
    seq = state.integer(schedule["occurrence_sequence"], "sequence", 1)
    rev = state.integer(schedule["revision"], "revision", 1)
    cycle = state.integer(schedule["recurrence_cycle"], "cycle")
    if (schedule["status"] != "Active"
            or seq != state.integer(expected_sequence, "expected sequence", 1)
            or rev != state.integer(expected_revision, "expected revision", 1)
            or state.day(schedule["next_due"]) != state.day(expected_due)):
        raise ValueError("Inactive or stale aircon cleaning occurrence")
    actual = state.day(completed_on)
    earliest = state.day(schedule["earliest_completion"])
    if schedule.get("last_completion"):
        earliest = max(earliest, state.day(schedule["last_completion"]) + timedelta(days=1))
    # Date-only entry cannot establish which assignment applied on a swap day.
    # Same-day installations at midnight cover the complete calendar day.
    installed = context["installed_on"]
    if actual < installed.date() or (actual == installed.date() and installed.time() != time.min):
        raise ValueError("Cleaning date precedes or is ambiguous for this installation; review required")
    next_due = next_after_completion(
        mode=schedule["recurrence_mode"], anchor=state.day(schedule["recurrence_anchor"]),
        interval=schedule["interval_count"], unit=schedule["interval_unit"],
        cycle=cycle, current_due=state.day(schedule["next_due"]), completed_on=actual,
        today=local_time(as_of).date(), not_before=earliest)
    fixed = schedule["recurrence_mode"] == "Fixed Anchor"
    evidence = {k:context[k] for k in ("operational_asset","company","equipment",
                "equipment_asset_assignment","department","physical_location","room")}
    evidence.update(occurrence_key="AC-O-"+state.digest(schedule["schedule_key"], seq),
                    occurrence_sequence=seq, schedule_revision=rev,
                    original_due=state.day(expected_due), completed_on=actual,
                    next_due_at_completion=next_due)
    updates = dict(next_due=next_due, last_completion=actual,
                   occurrence_sequence=state.integer(seq+1,"next sequence",1),
                   recurrence_anchor=state.day(schedule["recurrence_anchor"]) if fixed else next_due,
                   recurrence_cycle=state.integer(cycle+1,"next cycle") if fixed else 0)
    return evidence, updates

def validate_selection(rows):
    """Require exact installation evidence on each explicitly completed unit."""
    from ccpcerp.ccpc_erp.aircon_state import validate_selection as base_selection
    if type(rows) is not list or not 1 <= len(rows) <= state.MAX_BATCH:
        raise ValueError("Select 1 to 200 completed aircon units")
    refs, payload = {}, []
    for row in rows:
        if type(row) is not dict or not {"assignment", "equipment"} <= row.keys():
            raise ValueError("Exact aircon installation evidence is required")
        key = state.text(row.get("schedule"), "schedule")
        if key in refs:
            raise ValueError("Repeated schedule in batch")
        refs[key] = dict(assignment=state.text(row["assignment"], "assignment"),
                         equipment=state.text(row["equipment"], "equipment"))
        payload.append({k:v for k,v in row.items() if k not in ("assignment","equipment")})
    return [dict(row, **refs[row["schedule"]]) for row in base_selection(payload)]


def due_groups(rows, *, company, through, locations, room=None):
    """Group admitted current installations by physical location, not department."""
    company=state.text(company,"company")
    end=state.day(through)
    if type(locations) not in (list,tuple) or not locations:
        raise ValueError("Explicit physical location scope required")
    allowed={state.text(v,"physical location") for v in locations}
    if len(allowed)!=len(locations):
        raise ValueError("Duplicate physical location")
    room=state.optional_text(room,"room") or None
    groups,seen,assignments={},set(),set()
    for row in rows:
        if row["company"]!=company or row["physical_location"] not in allowed:
            raise ValueError("Aircon worklist outside admitted scope")
        unit=state.text(row["operational_asset"],"operational asset")
        assignment=state.text(row["equipment_asset_assignment"],"assignment")
        state.text(row["equipment"],"equipment")
        state.text(row["department"],"department")
        if row["schedule_key"]!=schedule_key(unit) or unit in seen or assignment in assignments:
            raise ValueError("Invalid or duplicate aircon unit or installation")
        seen.add(unit)
        assignments.add(assignment)
        state.integer(row["occurrence_sequence"],"sequence",1)
        state.integer(row["revision"],"revision",1)
        if row["status"]!="Active" or state.day(row["next_due"])>end:
            continue
        if room is not None and row.get("room")!=room:
            continue
        groups.setdefault(row["physical_location"],[]).append(dict(row))
    return [(location,sorted(group,key=lambda r:(r.get("room") or "",
                state.day(r["next_due"]),r["equipment"],r["operational_asset"])))
            for location,group in sorted(groups.items())]
