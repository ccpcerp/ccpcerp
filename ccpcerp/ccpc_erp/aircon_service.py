"""Private native aircon setup and completion; no whitelist or commit.

Separate explicit per-user company/location opt-in plus existing generic
Company/Department grants and native Equipment Registry read. Caller owns
the outer transaction. No inventory, accounting, Job Order or scheduler write.
"""
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import now_datetime

from ccpcerp.ccpc_erp import aircon_state as ac, pm_state as state
from ccpcerp.ccpc_erp.aircon_write_guard import TOKEN

SCHEDULE = "CCPC Aircon Schedule"
OCCURRENCE = "CCPC Aircon Occurrence"
PLANNER = "Maintenance Supervisor"
PERFORMER = "Aircon Maintenance Personnel"
TABLES = {dt: "tab" + dt for dt in ("User", "Company", "Department",
          "Equipment Registry", "CCPC Section", SCHEDULE, OCCURRENCE)}
SNAPSHOT = ("equipment", "company", "department", "section", "physical_location",
            "room", "recurrence_mode", "interval_count", "interval_unit",
            "recurrence_anchor", "recurrence_cycle", "occurrence_sequence")


def require(ok, message, permission=False):
    if not ok:
        frappe.throw(message, frappe.PermissionError if permission else frappe.ValidationError)


def _locked(dt, name):
    rows = frappe.db.sql("SELECT * FROM `" + TABLES[dt] + "` WHERE name=%s FOR UPDATE",
                         (name,), as_dict=True)
    require(len(rows) == 1 and rows[0].name == name, "Missing exact aircon context.")
    return rows[0]


def _grant(actor, kind, value):
    rows = frappe.db.sql(
        "SELECT for_value FROM `tabUser Permission` WHERE user=%s AND allow=%s "
        "AND for_value=%s AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')='' "
        "ORDER BY name FOR UPDATE", (actor, kind, value), as_dict=True)
    require(any(r.for_value == value for r in rows), "Missing exact equipment scope.", True)


def _authority(role, company, physical_location):
    require(frappe.conf.get("ccpc_aircon_review_enabled") is True,
            "Aircon maintenance review is disabled.", True)
    actor = frappe.session.user
    require(isinstance(actor, str) and actor and actor.strip() == actor
            and actor.casefold() not in ("administrator", "guest"),
            "A named aircon user is required.", True)
    state.text(company, "company")
    state.text(physical_location, "physical location")
    scopes = frappe.conf.get("ccpc_aircon_review_scopes")
    require(type(scopes) is list and all(type(r) is list and len(r) == 3
            and all(type(v) is str and v and v.strip() == v and len(v) <= 140
                    for v in r) for r in scopes),
            "Invalid aircon scope configuration.", True)
    require([actor, company, physical_location] in scopes,
            "Aircon location is not enabled for this user.", True)
    user = _locked("User", actor)
    require(user.enabled == 1 and user.user_type == "System User",
            "An enabled System User is required.", True)
    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parentfield='roles' "
        "AND parent=%s ORDER BY role,name FOR UPDATE", (actor,), as_dict=True)
    require(role in {r.role for r in roles}, "Missing explicit aircon role.", True)
    _grant(actor, "Company", company)
    _locked("Company", company)
    return actor


def _equipment(names, company, physical_location, actor):
    # Read candidate departments, lock them before equipment, then recheck
    # current locked rows. Missing location never widens access.
    refs = {}
    for name in sorted(set(names)):
        rows = frappe.db.sql("SELECT name,company,department,physical_location "
                             "FROM `tabEquipment Registry` WHERE name=%s", (name,), as_dict=True)
        require(len(rows) == 1 and rows[0].name == name and rows[0].company == company
                and rows[0].physical_location == physical_location,
                "Equipment outside selected physical location.", True)
        refs[name] = state.text(rows[0].department, "department")
    for name in sorted(set(refs.values())):
        _grant(actor, "Department", name)
        dept = _locked("Department", name)
        require(dept.company == company and not dept.disabled and not dept.is_group,
                "Invalid equipment department.")
    result = {}
    for name in sorted(refs):
        eq = _locked("Equipment Registry", name)
        require(eq.equipment_number == name and eq.company == company
                and eq.department == refs[name] and eq.physical_location == physical_location
                and eq.status == "Active", "Equipment scope changed; reload before saving.")
        if eq.section:
            sec = _locked("CCPC Section", eq.section)
            require(not sec.disabled and sec.company == company and sec.department == eq.department,
                    "Invalid equipment section.")
        doc = frappe.get_doc("Equipment Registry", name, for_update=True)
        require(frappe.has_permission("Equipment Registry", ptype="read", doc=doc,
                                      user=actor, throw=False),
                "Equipment read permission is required.", True)
        result[name] = eq
    return result


def _indexes():
    for dt, field in ((SCHEDULE, "schedule_key"), (SCHEDULE, "equipment"),
                      (OCCURRENCE, "occurrence_key")):
        indexes = frappe.db.sql("SHOW INDEX FROM `" + TABLES[dt] + "`", as_dict=True)
        names = {r.Key_name for r in indexes if r.Column_name == field
                 and int(r.Non_unique) == 0 and int(r.Seq_in_index) == 1 and r.Sub_part is None}
        require(any(sum(r.Key_name == key for r in indexes) == 1 for key in names),
                "Required full aircon unique index is missing.")


def _write(doc, insert):
    doc.flags["_ccpc_aircon_write_token"] = TOKEN
    try:
        if insert:
            doc.insert(ignore_permissions=True)
        else:
            doc.save(ignore_permissions=True)
    finally:
        doc.flags.pop("_ccpc_aircon_write_token", None)
    return doc


def _atomic(action):
    marker = "ccpc_aircon_" + uuid4().hex
    frappe.db.savepoint(marker)
    try:
        return action()
    except Exception:
        frappe.db.rollback(save_point=marker)
        raise


def create_schedule(*, company, physical_location, equipment, first_due,
                    earliest_completion, interval_count, interval_unit,
                    recurrence_mode, room=None):
    """Initial schedule only, not a revision or location transfer operation."""
    def work():
        actor = _authority(PLANNER, company, physical_location)
        _indexes()
        eq = _equipment([state.text(equipment, "equipment")], company, physical_location, actor)[equipment]
        initial = ac.registry_state(eq, first_due=first_due,
                    earliest_completion=earliest_completion, interval_count=interval_count,
                    interval_unit=interval_unit, recurrence_mode=recurrence_mode, room=room)
        require(not frappe.db.sql("SELECT name FROM `tabCCPC Aircon Schedule` "
                                 "WHERE equipment=%s FOR UPDATE", (equipment,)),
                "Aircon already has a cleaning schedule.")
        doc = _write(frappe.get_doc(dict(doctype=SCHEDULE, **initial,
                     section=eq.section or None, configured_by=actor, configured_at=now_datetime())), True)
        require(doc.name == initial["schedule_key"], "Unexpected aircon schedule identity.")
        return doc.name
    return _atomic(work)


def validate_selection(rows):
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


def complete_selected(*, company, physical_location, rows, paper_reference=None):
    """Only completed selected units; one transaction across departments."""
    selection = validate_selection(rows)
    paper = state.optional_text(paper_reference, "paper reference")
    def work():
        actor = _authority(PERFORMER, company, physical_location)
        _indexes()
        refs = {}
        for row in selection:
            values = frappe.db.sql("SELECT name,equipment FROM `tabCCPC Aircon Schedule` "
                                   "WHERE name=%s", (row["schedule"],), as_dict=True)
            require(len(values) == 1 and values[0].name == row["schedule"], "Unknown aircon schedule.")
            refs[row["schedule"]] = values[0].equipment
        equipment = _equipment(refs.values(), company, physical_location, actor)
        prepared = []
        today = datetime.now(ZoneInfo("Asia/Manila")).date()
        for row in selection:
            current = _locked(SCHEDULE, row["schedule"])
            eq = equipment[refs[row["schedule"]]]
            require(current.name == current.schedule_key == ac.schedule_key(eq.name)
                    and current.equipment == eq.name and current.company == eq.company
                    and current.department == eq.department
                    and current.physical_location == eq.physical_location
                    and (current.section or None) == (eq.section or None),
                    "Aircon schedule scope changed; reviewed relocation required.")
            evidence, updates = ac.transition(current, expected_sequence=row["sequence"],
                    expected_revision=row["revision"], expected_due=row["due"],
                    completed_on=row["completed_on"], today=today)
            require(not frappe.db.sql("SELECT name FROM `tabCCPC Aircon Occurrence` "
                    "WHERE occurrence_key=%s FOR UPDATE", (evidence["occurrence_key"],)),
                    "Cleaning cycle already recorded.")
            values = {key:current[key] for key in SNAPSHOT}
            values.update(evidence, schedule=current.name, schedule_revision=current.revision,
                    equipment_number_snapshot=eq.equipment_number,
                    equipment_description_snapshot=eq.equipment_description,
                    performed_by=actor, recorded_by=actor, recorded_at=now_datetime(),
                    remarks=row["remarks"] or None, paper_reference=paper or None)
            prepared.append((current.name, values, updates))
        result = []
        for name, values, updates in prepared:
            doc = _write(frappe.get_doc(dict(doctype=OCCURRENCE, **values)), True)
            require(doc.name == values["occurrence_key"], "Unexpected aircon occurrence identity.")
            schedule = frappe.get_doc(SCHEDULE, name, for_update=True)
            schedule.update(updates)
            _write(schedule, False)
            result.append(dict(schedule=name, occurrence=doc.name, next_due=updates["next_due"].isoformat()))
        return result
    return _atomic(work)
