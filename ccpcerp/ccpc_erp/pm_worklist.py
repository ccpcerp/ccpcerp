"""Private read-only departmental lubrication worklist.

No whitelist, occurrence generation, transaction commit or scheduler dependency.
The caller must use an admitted fresh request/consistent read context. Native
permission checks may populate framework caches; no cache freshness claim.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import frappe

from ccpcerp.ccpc_erp import pm_state as state
from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES, due_on
from ccpcerp.ccpc_erp.pm_service import PLANNER, PERFORMER, _enabled, _require

MAX_REPORT_ROWS = 1000


def _read_authority(company, department):
    _enabled()
    actor = frappe.session.user
    _require(isinstance(actor, str) and actor.strip() == actor and actor
             and actor.casefold() not in ("administrator", "guest"),
             "A named PM user is required.", True)
    users = frappe.db.sql(
        "SELECT name,enabled,user_type FROM `tabUser` WHERE name=%s", (actor,), as_dict=True)
    _require(len(users) == 1 and users[0].name == actor and users[0].enabled == 1
             and users[0].user_type == "System User", "An enabled System User is required.", True)
    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parentfield='roles' "
        "AND parent=%s", (actor,), as_dict=True)
    _require(bool({PLANNER, PERFORMER} & {r.role for r in roles}), "Missing PM role.", True)
    for kind, value in (("Company", company), ("Department", department)):
        state.text(value, kind)
        grants = frappe.db.sql(
            "SELECT for_value FROM `tabUser Permission` WHERE user=%s AND allow=%s "
            "AND for_value=%s AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')=''",
            (actor, kind, value), as_dict=True)
        _require(any(r.for_value == value for r in grants), "Missing exact PM scope.", True)
    dept = frappe.db.get_value("Department", department,
                               ["name", "company", "disabled", "is_group"], as_dict=True)
    _require(dept and dept.name == department and dept.company == company
             and not dept.disabled and not dept.is_group, "Invalid PM Department.")
    return actor


def due_worklist(*, company, department, category, through, start=None,
                 include_overdue=True, section=None):
    """One category, one authorized Department; never silently truncate."""
    _require(category in CATEGORIES, "Invalid lubrication category.")
    end = state.day(through)
    begin = state.day(start) if start is not None else None
    _require(begin is None or begin <= end, "Invalid report date range.")
    _require(type(include_overdue) is bool, "Invalid overdue filter.")
    _require(include_overdue or begin is not None, "Start date required without overdue.")
    actor = _read_authority(company, department)
    params = [company, department, category, end]
    query = """SELECT s.name,s.schedule_key,s.equipment,s.company,s.department,s.section,
        s.category,s.maintenance_point,s.task_description,s.instruction_reference,
        s.lubricant,s.lubricant_specification,s.planned_quantity_recorded,s.planned_quantity,
        s.quantity_uom,s.recurrence_mode,s.recurrence_anchor,s.recurrence_cycle,
        s.interval_count,s.interval_unit,s.revision,s.occurrence_sequence,s.next_due,
        s.last_completion
        FROM `tabCCPC PM Schedule` s
        WHERE s.company=%s AND s.department=%s AND s.category=%s
          AND s.status='Active' AND s.next_due<=%s"""
    if section is not None:
        section = state.text(section, "section")
        sec = frappe.db.get_value("CCPC Section", section,
                                 ["name", "company", "department", "disabled"], as_dict=True)
        _require(sec and sec.name == section and sec.company == company
                 and sec.department == department and not sec.disabled, "Invalid PM Section.")
        query += " AND s.section=%s"
        params.append(section)
    if not include_overdue:
        query += " AND s.next_due>=%s"
        params.append(begin)
    query += " ORDER BY s.next_due,s.section,s.equipment,s.name LIMIT %s"
    params.append(MAX_REPORT_ROWS + 1)
    candidates = frappe.db.sql(query, tuple(params), as_dict=True)
    _require(len(candidates) <= MAX_REPORT_ROWS,
             "Worklist exceeds 1000 schedules; narrow the date or Section scope.")
    output = []
    excluded = 0
    equipment = {}
    sections = {}
    printed_at = datetime.now(ZoneInfo("Asia/Manila"))
    today = printed_at.date()
    for row in candidates:
        # SQL collations may compare equivalent but non-identical names.
        _require(row.company == company and row.department == department and row.category == category
                 and (section is None or row.section == section), "PM report scope mismatch.")
        if row.equipment not in equipment:
            doc = frappe.get_doc("Equipment Registry", row.equipment)
            _require(frappe.has_permission("Equipment Registry", ptype="read", doc=doc,
                                           user=actor, throw=False),
                     "Equipment read permission is required.", True)
            equipment[row.equipment] = doc
        eq = equipment[row.equipment]
        # Do not expose old schedule details after an unreviewed transfer.
        if (eq.name != row.equipment or eq.equipment_number != eq.name
                or eq.company != company or eq.department != department
                or eq.status != "Active" or (eq.section or None) != (row.section or None)):
            excluded += 1
            continue
        if row.section:
            if row.section not in sections:
                sections[row.section] = frappe.db.get_value("CCPC Section", row.section,
                     ["name","company","department","disabled"], as_dict=True)
            sec = sections[row.section]
            if not sec or sec.name != row.section or sec.company != company or sec.department != department or sec.disabled:
                excluded += 1
                continue
        _require(row.name == row.schedule_key == state.schedule_key(
            row.equipment, row.category, row.maintenance_point), "PM schedule identity drift.")
        due = state.day(row.next_due)
        _require(due == due_on(state.day(row.recurrence_anchor), row.interval_count,
                               row.interval_unit, row.recurrence_cycle), "PM recurrence drift.")
        if row.recurrence_mode == "Completion Based":
            _require(row.recurrence_cycle == 0, "PM recurrence drift.")
        else:
            _require(row.recurrence_mode == "Fixed Anchor", "Invalid recurrence mode.")
        key = state.occurrence_key(row.name, row.occurrence_sequence)
        _require(not frappe.db.exists("CCPC PM Occurrence", key), "PM cycle already recorded.")
        output.append(dict(schedule=row.name, sequence=row.occurrence_sequence,
             revision=row.revision, occurrence_key=key, equipment=eq.name,
             equipment_number=eq.equipment_number, equipment_description=eq.equipment_description,
             section=row.section, physical_location=eq.physical_location,
             category=row.category, maintenance_point=row.maintenance_point,
             task_description=row.task_description, instruction_reference=row.instruction_reference,
             lubricant=row.lubricant, lubricant_specification=row.lubricant_specification,
             planned_quantity=row.planned_quantity if row.planned_quantity_recorded else None,
             quantity_uom=row.quantity_uom if row.planned_quantity_recorded else None,
             due=due.isoformat(), last_completion=state.day(row.last_completion).isoformat()
                 if row.last_completion else None, overdue=due < today))
    return dict(company=company, department=department, category=category, section=section,
                start=begin.isoformat() if begin else None, through=end.isoformat(),
                include_overdue=include_overdue, as_of=today.isoformat(),
                printed_at=printed_at.isoformat(timespec="seconds"),
                rows=output, unavailable_count=excluded)
