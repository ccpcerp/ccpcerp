"""Equipment-scoped read-only lubrication history from canonical occurrences."""
import frappe

from ccpcerp.ccpc_erp import pm_state as state
from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES, due_on
from ccpcerp.ccpc_erp.pm_service import _require
from ccpcerp.ccpc_erp.pm_worklist import _read_authority

MAX_SCHEDULES = 200
MAX_PAGE = 50


def equipment_history(*, equipment, company, department, category=None,
                      start=None, through=None, page_size=25,
                      before_date=None, before_name=None):
    """Current equipment and exact historical scope only.

    Inactive equipment history remains visible. A transfer does not grant access
    to prior scope history; cross-scope historical review is a separate feature.
    No creation, duplicate history table, or unbounded history fetch.
    """
    name = state.text(equipment, "equipment")
    actor = _read_authority(company, department)
    eq = frappe.get_doc("Equipment Registry", name)
    _require(eq.name == name and eq.equipment_number == name and eq.company == company
             and eq.department == department, "Equipment history is outside the selected scope.", True)
    _require(frappe.has_permission("Equipment Registry", ptype="read", doc=eq,
                                   user=actor, throw=False),
             "Equipment read permission is required.", True)
    _require(category is None or category in CATEGORIES, "Invalid lubrication category.")
    start = state.day(start) if start is not None else None
    through = state.day(through) if through is not None else None
    _require(start is None or through is None or start <= through, "Invalid history date range.")
    limit = state.integer(page_size, "history page size", 1)
    _require(limit <= MAX_PAGE, "History page size exceeds 50.")
    _require((before_date is None) == (before_name is None), "Incomplete history cursor.")
    if before_name is not None:
        before_name = state.text(before_name, "history cursor")
        _require(before_name.startswith("PM-O-") and len(before_name) == 69
                 and all(c in "0123456789abcdef" for c in before_name[5:]), "Invalid history cursor.")
        before_date = state.day(before_date)

    schedules = frappe.db.sql(
        """SELECT name,schedule_key,equipment,company,department,section,category,
        maintenance_point,recurrence_mode,interval_count,interval_unit,recurrence_anchor,
        recurrence_cycle,occurrence_sequence,revision,last_completion,next_due,status
        FROM `tabCCPC PM Schedule` WHERE equipment=%s AND company=%s AND department=%s
        ORDER BY category,maintenance_point,name LIMIT %s""",
        (name, company, department, MAX_SCHEDULES + 1), as_dict=True)
    _require(len(schedules) <= MAX_SCHEDULES, "Equipment has too many schedules; review required.")
    summary = []
    for row in schedules:
        _require(row.equipment == name and row.company == company and row.department == department
                 and row.name == row.schedule_key == state.schedule_key(
                     name, row.category, row.maintenance_point), "PM schedule identity drift.")
        _require(state.day(row.next_due) == due_on(state.day(row.recurrence_anchor),
                 row.interval_count, row.interval_unit, row.recurrence_cycle), "PM recurrence drift.")
        summary.append(dict(category=row.category, maintenance_point=row.maintenance_point,
                            interval_count=row.interval_count, interval_unit=row.interval_unit,
                            recurrence_mode=row.recurrence_mode, status=row.status,
                            current_section_matches=(row.section or None) == (eq.section or None),
                            last_completion=str(row.last_completion) if row.last_completion else None,
                            next_due=str(row.next_due)))

    query = """SELECT name,occurrence_key,schedule,occurrence_sequence,schedule_revision,
        equipment,equipment_number_snapshot,company,department,section,category,
        maintenance_point,lubricant,lubricant_specification,actual_quantity_recorded,
        actual_quantity,actual_quantity_uom,original_due,completed_on,next_due_at_completion,
        performed_by,recorded_by,recorded_at,remarks,paper_reference
        FROM `tabCCPC PM Occurrence`
        WHERE equipment=%s AND company=%s AND department=%s"""
    params = [name, company, department]
    if category is not None:
        query += " AND category=%s"
        params.append(category)
    if start is not None:
        query += " AND completed_on>=%s"
        params.append(start)
    if through is not None:
        query += " AND completed_on<=%s"
        params.append(through)
    if before_name is not None:
        query += " AND (completed_on<%s OR (completed_on=%s AND name<%s))"
        params.extend((before_date, before_date, before_name))
    query += " ORDER BY completed_on DESC,name DESC LIMIT %s"
    params.append(limit + 1)
    records = frappe.db.sql(query, tuple(params), as_dict=True)
    rows = []
    for row in records[:limit]:
        _require(row.equipment == name and row.equipment_number_snapshot == name
                 and row.company == company and row.department == department
                 and row.category in CATEGORIES and (category is None or row.category == category)
                 and row.name == row.occurrence_key == state.occurrence_key(row.schedule, row.occurrence_sequence)
                 and row.schedule == state.schedule_key(name, row.category, row.maintenance_point),
                 "PM history identity or scope drift.")
        rows.append(dict(name=row.name, category=row.category, maintenance_point=row.maintenance_point,
                         original_due=str(row.original_due), completed_on=str(row.completed_on),
                         next_due_at_completion=str(row.next_due_at_completion),
                         lubricant=row.lubricant, lubricant_specification=row.lubricant_specification,
                         actual_quantity=row.actual_quantity if row.actual_quantity_recorded else None,
                         actual_quantity_uom=row.actual_quantity_uom if row.actual_quantity_recorded else None,
                         performed_by=row.performed_by, recorded_by=row.recorded_by,
                         recorded_at=str(row.recorded_at), remarks=row.remarks,
                         paper_reference=row.paper_reference, section=row.section,
                         schedule_revision=row.schedule_revision))
    cursor = (dict(before_date=rows[-1]["completed_on"], before_name=rows[-1]["name"])
              if len(records) > limit else None)
    return dict(equipment=name, company=company, department=department,
                schedules=summary, rows=rows, next_cursor=cursor)
