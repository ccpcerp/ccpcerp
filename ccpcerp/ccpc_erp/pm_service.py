"""Private, default-disabled routine PM persistence service.

No whitelisted method, scheduler hook, role grants, or commit. The authorized
caller owns the transaction. A bulk request either saves all selected rows
or rolls back to its savepoint. Native integration acceptance is required
before exposing this service through a Desk endpoint.
"""
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import now_datetime

from ccpcerp.ccpc_erp import pm_state as state
from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES
from ccpcerp.ccpc_erp.pm_write_guard import TOKEN

SCHEDULE = "CCPC PM Schedule"
OCCURRENCE = "CCPC PM Occurrence"
PLANNER = "Maintenance Supervisor"
PERFORMER = "Lubrication Personnel"

# Only these constant identifiers may enter SQL. All values are parameters.
TABLES = {dt: "tab" + dt for dt in (
    "User", "Company", "Department", "Equipment Registry", "CCPC Section",
    "Item", "UOM", SCHEDULE, OCCURRENCE,
)}
SNAPSHOT = ("equipment", "company", "department", "section", "category",
            "maintenance_point", "task_description", "instruction_reference",
            "lubricant", "lubricant_specification", "planned_quantity_recorded",
            "planned_quantity", "quantity_uom", "recurrence_mode", "interval_count",
            "interval_unit", "recurrence_anchor", "recurrence_cycle",
            "occurrence_sequence")


def _require(ok, message, permission=False):
    if not ok:
        frappe.throw(message, frappe.PermissionError if permission else frappe.ValidationError)


def _enabled():
    _require(frappe.conf.get("ccpc_pm_review_enabled") is True,
             "Routine PM review is disabled.", True)


def _locked(dt, name):
    rows = frappe.db.sql("SELECT * FROM `" + TABLES[dt] + "` WHERE name=%s FOR UPDATE",
                         (name,), as_dict=True)
    _require(len(rows) == 1 and rows[0].name == name, "Missing or mismatched PM context.")
    return rows[0]


def _authority(role, company, department):
    _enabled()
    actor = frappe.session.user
    _require(isinstance(actor, str) and actor.strip() == actor and actor
             and actor.casefold() not in ("administrator", "guest"),
             "A named PM user is required.", True)
    user = _locked("User", actor)
    _require(user.enabled == 1 and user.user_type == "System User",
             "An enabled System User is required.", True)
    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parentfield='roles' "
        "AND parent=%s ORDER BY role,name FOR UPDATE", (actor,), as_dict=True)
    allowed_roles = (role,) if isinstance(role, str) else role
    _require(bool(set(allowed_roles) & {r.role for r in roles}), "Missing explicit PM role.", True)
    for kind, value in (("Company", company), ("Department", department)):
        state.text(value, kind)
        grants = frappe.db.sql(
            "SELECT for_value FROM `tabUser Permission` WHERE user=%s AND allow=%s "
            "AND for_value=%s AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')='' "
            "ORDER BY name FOR UPDATE", (actor, kind, value), as_dict=True)
        _require(any(r.for_value == value for r in grants), "Missing explicit PM scope.", True)
    _locked("Company", company)
    dept = _locked("Department", department)
    _require(dept.company == company and not dept.disabled and not dept.is_group,
             "Department must be an enabled leaf of the selected Company.")
    return actor


def _equipment(name, company, department, actor):
    row = _locked("Equipment Registry", name)
    _require(row.company == company and row.department == department
             and row.status == "Active" and row.equipment_number == row.name,
             "Equipment is inactive or outside the exact PM scope.")
    if row.section:
        section = _locked("CCPC Section", row.section)
        _require(not section.disabled and section.company == company
                 and section.department == department, "Invalid equipment section.")
    doc = frappe.get_doc("Equipment Registry", name, for_update=True)
    _require(frappe.has_permission("Equipment Registry", ptype="read", doc=doc,
                                   user=actor, throw=False),
             "Equipment read permission is required.", True)
    return row


def _indexes():
    for dt, field in ((SCHEDULE, "schedule_key"), (OCCURRENCE, "occurrence_key")):
        indexes = frappe.db.sql("SHOW INDEX FROM `" + TABLES[dt] + "`", as_dict=True)
        names = {r.Key_name for r in indexes if r.Column_name == field
                 and int(r.Non_unique) == 0 and int(r.Seq_in_index) == 1 and r.Sub_part is None}
        _require(any(sum(r.Key_name == key for r in indexes) == 1 for key in names),
                 "Required full PM unique index is missing.")


def _insert(dt, values):
    doc = frappe.get_doc(dict(doctype=dt, **values))
    doc.flags["_ccpc_pm_write_token"] = TOKEN
    try:
        doc.insert(ignore_permissions=True)
    finally:
        doc.flags.pop("_ccpc_pm_write_token", None)
    return doc


def _save_schedule(doc, updates):
    doc.update(updates)
    doc.flags["_ccpc_pm_write_token"] = TOKEN
    try:
        doc.save(ignore_permissions=True)
    finally:
        doc.flags.pop("_ccpc_pm_write_token", None)


def _atomic(action):
    marker = "ccpc_pm_" + uuid4().hex
    frappe.db.savepoint(marker)
    try:
        return action()
    except Exception:
        # If the DB has already aborted the transaction (e.g. deadlock),
        # rollback to savepoint may itself fail. The caller must abort too.
        frappe.db.rollback(save_point=marker)
        raise


def _today():
    return datetime.now(ZoneInfo("Asia/Manila")).date()


def create_schedule(*, company, department, equipment, category, maintenance_point,
                    task_description, instruction_reference, first_due,
                    earliest_completion, recurrence_mode, interval_count,
                    interval_unit, lubricant=None, lubricant_specification=None,
                    planned_quantity=None, quantity_uom=None):
    """Private initial setup by a named, scoped Maintenance Supervisor."""
    def work():
        actor = _authority(PLANNER, company, department)
        _indexes()
        eq = _equipment(state.text(equipment, "equipment"), company, department, actor)
        initial = state.initial_state(
            equipment=equipment, category=category, maintenance_point=maintenance_point,
            first_due=first_due, earliest_completion=earliest_completion,
            recurrence_mode=recurrence_mode, interval_count=interval_count,
            interval_unit=interval_unit)
        existing = frappe.db.sql(
            "SELECT name,schedule_key,equipment,category,maintenance_point FROM "
            "`tabCCPC PM Schedule` WHERE equipment=%s ORDER BY name FOR UPDATE",
            (equipment,), as_dict=True)
        for row in existing:
            _require(row.name == row.schedule_key == state.schedule_key(
                row.equipment, row.category, row.maintenance_point),
                "Existing PM schedule identity drift requires review.")
            _require(row.schedule_key != initial["schedule_key"],
                     "A schedule already exists for this equipment/category/point.")
        spec = state.optional_text(lubricant_specification, "lubricant specification")
        item = state.optional_text(lubricant, "lubricant")
        _require(item or spec, "Approved lubricant Item or specification is required.")
        if item:
            _require(not _locked("Item", item).disabled, "Lubricant Item is disabled.")
        recorded, qty, uom = state.quantity(planned_quantity, quantity_uom, positive=True)
        if uom:
            _locked("UOM", uom)
        doc = _insert(SCHEDULE, dict(
            **initial, equipment=eq.name, company=company, department=department,
            section=eq.section or None, category=category, maintenance_point=maintenance_point,
            task_description=state.text(task_description, "task description", 2000),
            instruction_reference=state.text(instruction_reference, "instruction reference", 2000),
            lubricant=item or None, lubricant_specification=spec or None,
            planned_quantity_recorded=recorded, planned_quantity=qty, quantity_uom=uom,
            configured_by=actor, configured_at=now_datetime()))
        _require(doc.name == initial["schedule_key"], "Unexpected PM schedule identity.")
        return doc.name
    return _atomic(work)


def complete_selected(*, company, department, category, rows, paper_reference=None):
    """Private completion by a named technician or supervisor, selected rows atomically."""
    selection = state.validate_selection(rows)
    _require(category in CATEGORIES, "Invalid lubrication category.")
    paper = state.optional_text(paper_reference, "paper reference")
    def work():
        actor = _authority((PLANNER, PERFORMER), company, department)
        _indexes()
        # Resolve exact selected names before locking equipment. Recheck all
        # identity/scope after locks; a stale snapshot cannot authorize writes.
        refs = {}
        for row in selection:
            ref = frappe.db.sql(
                "SELECT name,equipment FROM `tabCCPC PM Schedule` WHERE name=%s",
                (row["schedule"],), as_dict=True)
            _require(len(ref) == 1 and ref[0].name == row["schedule"], "Unknown PM schedule.")
            refs[row["schedule"]] = ref[0].equipment
        equipment = {name: _equipment(name, company, department, actor)
                     for name in sorted(set(refs.values()))}
        prepared = []
        today = _today()
        for row in selection:
            current = _locked(SCHEDULE, row["schedule"])
            eq = equipment[refs[row["schedule"]]]
            _require(current.name == current.schedule_key and current.equipment == eq.name
                     and current.company == company and current.department == department
                     and (current.section or None) == (eq.section or None)
                     and current.category == category,
                     "Schedule context changed or is outside the selected worklist.")
            evidence, updates = state.transition(
                current, expected_sequence=row["sequence"], expected_revision=row["revision"],
                expected_due=row["due"], completed_on=row["completed_on"], today=today)
            _require(not frappe.db.exists(OCCURRENCE, evidence["occurrence_key"]),
                     "This maintenance cycle already has completion evidence.")
            recorded, qty, uom = state.quantity(row["quantity"], row["uom"])
            if uom:
                _locked("UOM", uom)
            values = {key: current[key] for key in SNAPSHOT}
            values.update(evidence, schedule=current.name, schedule_revision=current.revision,
                          equipment_number_snapshot=eq.equipment_number,
                          equipment_description_snapshot=eq.equipment_description,
                          actual_quantity_recorded=recorded, actual_quantity=qty,
                          actual_quantity_uom=uom, performed_by=actor, recorded_by=actor,
                          recorded_at=now_datetime(), remarks=row["remarks"] or None,
                          paper_reference=paper or None)
            prepared.append((current.name, values, updates))
        result = []
        for name, values, updates in prepared:
            doc = _insert(OCCURRENCE, values)
            _require(doc.name == values["occurrence_key"], "Unexpected completion identity.")
            _save_schedule(frappe.get_doc(SCHEDULE, name, for_update=True), updates)
            result.append(dict(schedule=name, occurrence=doc.name, next_due=updates["next_due"].isoformat()))
        return result
    return _atomic(work)
