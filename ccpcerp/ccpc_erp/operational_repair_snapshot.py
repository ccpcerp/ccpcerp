"""Pure selected-component evidence for Work Request and Job Order.

The native caller admits exact current rows and permissions under locks.
A linked Job Order copies historical Work Request evidence, not today's unit.
"""
from ccpcerp.ccpc_erp.pm_state import text, optional_text
from ccpcerp.ccpc_erp.operational_assignment_state import timestamp, component_key

FIELDS = ("affected_component_assignment", "operational_asset", "component_position")


def selected_snapshot(*, selection, equipment, company, department, position,
                      assignment, unit, as_of):
    selection = text(selection, "affected component assignment")
    equipment = text(equipment, "equipment")
    company = text(company, "company")
    department = text(department, "department")
    start, now = timestamp(assignment["installed_on"]), timestamp(as_of)
    identity = text(assignment["operational_asset"], "operational asset")
    component = text(assignment["component_position"], "component position")
    if (assignment["name"] != selection or assignment["equipment"] != equipment
            or assignment["company"] != company or assignment.get("removed_on")
            or start > now or position["name"] != equipment
            or position["equipment_number"] != equipment or position["company"] != company
            or position["department"] != department or position["status"] != "Active"
            or unit["name"] != identity or unit["asset_id"] != identity
            or unit["company"] != company
            or optional_text(unit.get("native_asset"), "native Asset")
                != optional_text(assignment.get("asset"), "native Asset")
            or assignment["component_position_key"] != component_key(component)):
        raise ValueError("Affected component is not currently assigned to this equipment")
    return dict(affected_component_assignment=selection, operational_asset=identity,
                component_position=component)


def historical_snapshot(source):
    values = {field: optional_text(source.get(field), field) or None for field in FIELDS}
    if any(values.values()) and not all(values.values()):
        raise ValueError("Incomplete historical component snapshot")
    return values


def assert_immutable(before, after):
    if historical_snapshot(before) != historical_snapshot(after):
        raise ValueError("Affected component snapshot cannot change after saving")
    if before.get("affected_component_assignment"):
        if any(before.get(field) != after.get(field)
               for field in ("equipment", "company", "department", "request_type")):
            raise ValueError("Original component repair context cannot change after saving")
