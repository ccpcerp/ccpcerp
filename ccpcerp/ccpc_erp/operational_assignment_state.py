"""Pure multi-component assignment admission for the existing assignment ledger.

No database access. Native caller must supply complete current and historical
rows, resolve exact identities/aliases, lock all affected resources and persist
a whole transfer atomically. Legacy singleton assignments retain their meaning
until an explicitly reviewed mapping is available.
"""
from datetime import datetime
import unicodedata

from ccpcerp.ccpc_erp.pm_state import text, optional_text


def component_key(label):
    return text(" ".join(unicodedata.normalize("NFKC", text(label, "component position"))
                         .casefold().split()), "normalized component position")


def timestamp(value):
    if type(value) is str:
        value = datetime.fromisoformat(value)
    if type(value) is not datetime or value.tzinfo is not None:
        raise ValueError("Expected plant-local assignment timestamp")
    return value


def assignment_identity(row):
    """The optional native link is an alias, never a second physical unit."""
    unit = optional_text(row.get("operational_asset"), "operational asset")
    native = optional_text(row.get("asset"), "native Asset")
    if not unit and not native:
        raise ValueError("Missing physical asset identity")
    component = optional_text(row.get("component_position"), "component position")
    if bool(unit) != bool(component):
        raise ValueError("Operational asset requires a component position; legacy assignment has none")
    return unit, native, component_key(component) if component else None


def validate_assignment(candidate, existing, *, equipment, unit, as_of):
    """Validate one proposed operational assignment against admitted history.

    Rows use half-open occupancy intervals [installed_on, removed_on).
    Old native-only rows without a component position reserve the whole
    equipment until explicitly reconciled. Never infer a component from a name.
    """
    name = text(candidate["equipment"], "equipment")
    company = text(candidate["company"], "company")
    op, native, slot = assignment_identity(candidate)
    if (not op or equipment["name"] != name or equipment["company"] != company
            or equipment["status"] != "Active" or unit["asset_id"] != op
            or unit["company"] != company
            or native != optional_text(unit.get("native_asset"), "native Asset")):
        raise ValueError("Invalid operational assignment context")
    start = timestamp(candidate["installed_on"])
    end = timestamp(candidate["removed_on"]) if candidate.get("removed_on") else None
    now = timestamp(as_of)
    if start > now or (end is not None and (end <= start or end > now)):
        raise ValueError("Invalid assignment dates")
    seen = set()
    for row in existing:
        key = text(row["name"], "assignment")
        if key in seen:
            raise ValueError("Duplicate assignment history row")
        seen.add(key)
        other_unit, other_native, other_slot = assignment_identity(row)
        other_start = timestamp(row["installed_on"])
        other_end = timestamp(row["removed_on"]) if row.get("removed_on") else None
        if other_end is not None and other_end <= other_start:
            raise ValueError("Invalid existing assignment dates")
        if ((end is not None and other_start >= end)
                or (other_end is not None and other_end <= start)):
            continue
        if (op == other_unit or (native and native == other_native)):
            raise ValueError("Physical asset has an overlapping assignment")
        if name == row["equipment"] and (other_slot is None or slot == other_slot):
            raise ValueError("Component position is already occupied or legacy mapping is required")
    return dict(candidate, component_position_key=slot)


MAX_MOVEMENT_OPERATIONS = 50


def movement_selection(close, install, reason):
    """Explicit, bounded and deterministic movement input, without authority overrides."""
    if type(close) is not list or type(install) is not list or not 1 <= len(close)+len(install) <= MAX_MOVEMENT_OPERATIONS:
        raise ValueError("Select 1 to 50 assignment operations")
    closed = [text(n, "assignment") for n in close]
    if len(set(closed)) != len(closed):
        raise ValueError("Duplicate assignment closure")
    prepared = []
    for row in install:
        if type(row) is not dict or set(row) != {"equipment", "operational_asset", "component_position"}:
            raise ValueError("Invalid installation fields")
        prepared.append({k:text(v,k) for k,v in row.items()})
    if len({r["operational_asset"] for r in prepared}) != len(prepared):
        raise ValueError("Duplicate physical asset selection")
    if len({(r["equipment"],component_key(r["component_position"])) for r in prepared}) != len(prepared):
        raise ValueError("Duplicate component position selection")
    return sorted(closed), sorted(prepared, key=lambda r:(r["equipment"],r["operational_asset"])), text(reason,"movement reason",2000)
