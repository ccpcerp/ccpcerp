"""Private native aircon setup and completion; no whitelist or commit.

Separate explicit per-user company/location opt-in plus existing generic
Company/Department grants and native Equipment Registry read. Caller owns
the outer transaction. No inventory, accounting, Job Order or scheduler write.
"""
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

from ccpcerp.ccpc_erp import aircon_asset_state as ac, pm_state as state
from ccpcerp.ccpc_erp.aircon_write_guard import TOKEN

SCHEDULE = "CCPC Aircon Schedule"
OCCURRENCE = "CCPC Aircon Occurrence"
PLANNER = "Maintenance Supervisor"
PERFORMER = "Aircon Maintenance Personnel"
TABLES = {dt: "tab" + dt for dt in ("User", "Company", "Department",
          "Equipment Registry", "CCPC Section", "CCPC Operational Asset",
          "Equipment Asset Assignment", SCHEDULE, OCCURRENCE)}
SNAPSHOT = ("recurrence_mode", "interval_count", "interval_unit",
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
    allowed_roles = (role,) if isinstance(role, str) else role
    require(bool(set(allowed_roles) & {r.role for r in roles}), "Missing explicit aircon role.", True)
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
        # Technicians are authorized only for the limited aircon projection,
        # not generic Equipment Registry access. Exact department, company,
        # location, named-user role and current installation are checked by
        # the service. A supervisor without the performer role must retain
        # ordinary native document permission.
        native_read = frappe.has_permission("Equipment Registry", ptype="read", doc=doc,
                                           user=actor, throw=False)
        if not native_read:
            _authority(PERFORMER, company, physical_location)
        result[name] = eq
    return result


def _indexes():
    for dt, field in ((SCHEDULE, "schedule_key"), (SCHEDULE, "operational_asset"),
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


def _legacy_guard():
    # The held prototype never admitted records. Do not reinterpret any
    # unexpected position-keyed rows or incomplete historical evidence.
    for dt in (SCHEDULE, OCCURRENCE):
        require(frappe.db.has_column(dt, "operational_asset"), "Aircon unit schema is unavailable.")
        require(not frappe.db.sql("SELECT name FROM `"+TABLES[dt]+"` "
            "WHERE IFNULL(operational_asset,'')='' LIMIT 1 FOR UPDATE"),
            "Legacy aircon records require reviewed reconciliation.")


def _installation(unit_id, assignment_id, eq, company, now):
    unit = _locked("CCPC Operational Asset", unit_id)
    require(unit.name == unit.asset_id == unit_id and unit.company == company
            and unit.equipment_type.strip().casefold() == "aircon",
            "Select an Aircon Operational Asset in this company.")
    rows = frappe.db.sql("SELECT * FROM `tabEquipment Asset Assignment` "
        "WHERE operational_asset=%s AND removed_on IS NULL ORDER BY name FOR UPDATE",
        (unit_id,), as_dict=True)
    require(len(rows)==1 and rows[0].name==assignment_id
            and rows[0].equipment==eq.name and rows[0].company==company
            and (rows[0].asset or None)==(unit.native_asset or None),
            "Aircon installation changed; reload before saving.")
    from ccpcerp.ccpc_erp.operational_assignment_state import component_key
    row=rows[0]
    require(row.component_position_key==component_key(row.component_position)
            and ac.local_time(row.installed_on)<=now,"Invalid current aircon installation.")
    return row


def create_schedule(*, company, physical_location, equipment, operational_asset,
                    assignment, first_due, earliest_completion, interval_count,
                    interval_unit, recurrence_mode):
    """Configure the physical unit once; never persist its current location as identity."""
    def work():
        actor = _authority(PLANNER, company, physical_location)
        _indexes()
        _legacy_guard()
        eq = _equipment([state.text(equipment, "equipment")], company, physical_location, actor)[equipment]
        now=now_datetime()
        _installation(state.text(operational_asset,"operational asset"),
                      state.text(assignment,"assignment"),eq,company,now)
        initial=ac.initial_state(operational_asset=operational_asset,company=company,
                    first_due=first_due,earliest_completion=earliest_completion,
                    interval_count=interval_count,interval_unit=interval_unit,
                    recurrence_mode=recurrence_mode)
        require(not frappe.db.sql("SELECT name FROM `tabCCPC Aircon Schedule` "
            "WHERE operational_asset=%s FOR UPDATE",(operational_asset,)),
            "Aircon unit already has a cleaning schedule.")
        doc=_write(frappe.get_doc(dict(doctype=SCHEDULE,**initial,
                   configured_by=actor,configured_at=now)),True)
        require(doc.name==initial["schedule_key"],"Unexpected aircon schedule identity.")
        return doc.name
    return _atomic(work)


def complete_selected(*, company, physical_location, rows, paper_reference=None):
    """One transaction for selected, exact current installations across departments."""
    selection=ac.validate_selection(rows)
    paper=state.optional_text(paper_reference,"paper reference")
    def work():
        actor=_authority((PLANNER,PERFORMER),company,physical_location)
        _indexes()
        _legacy_guard()
        equipment=_equipment([row["equipment"] for row in selection],company,physical_location,actor)
        prepared=[]
        now=now_datetime()
        for row in selection:
            current=_locked(SCHEDULE,row["schedule"])
            require(current.name==current.schedule_key and current.company==company,
                    "Invalid aircon schedule scope.")
            eq=equipment[row["equipment"]]
            assignment=_installation(current.operational_asset,row["assignment"],eq,company,now)
            evidence,updates=ac.complete(current,assignment,eq,
                expected_assignment=row["assignment"],expected_equipment=row["equipment"],
                expected_sequence=row["sequence"],expected_revision=row["revision"],
                expected_due=row["due"],completed_on=row["completed_on"],as_of=now)
            require(not frappe.db.sql("SELECT name FROM `tabCCPC Aircon Occurrence` "
                "WHERE occurrence_key=%s FOR UPDATE",(evidence["occurrence_key"],)),
                "Cleaning cycle already recorded.")
            values={key:current[key] for key in SNAPSHOT}
            values.update(evidence,schedule=current.name,section=eq.section or None,
                equipment_number_snapshot=eq.equipment_number,
                equipment_description_snapshot=eq.equipment_description,
                performed_by=actor,recorded_by=actor,recorded_at=now,
                remarks=row["remarks"] or None,paper_reference=paper or None)
            prepared.append((current.name,values,updates))
        result=[]
        for name,values,updates in prepared:
            doc=_write(frappe.get_doc(dict(doctype=OCCURRENCE,**values)),True)
            require(doc.name==values["occurrence_key"],"Unexpected aircon occurrence identity.")
            schedule=frappe.get_doc(SCHEDULE,name,for_update=True)
            schedule.update(updates)
            _write(schedule,False)
            result.append(dict(schedule=name,occurrence=doc.name,next_due=updates["next_due"].isoformat()))
        return result
    return _atomic(work)


MAX_REPORT_ROWS = 1000


def due_worklist(*, company, physical_location, through):
    """Read current authorized unit schedules, without generating occurrences.

    Use the same authority/Company serialization as movement and completion.
    A department without an exact grant is not returned, even in the same building.
    """
    end=state.day(through)
    actor=_authority((PLANNER,PERFORMER),company,physical_location)
    _indexes()
    _legacy_guard()
    now=now_datetime()
    candidates=frappe.db.sql("""
        SELECT s.name AS schedule,a.name AS assignment,a.equipment,a.operational_asset
        FROM `tabCCPC Aircon Schedule` s
        INNER JOIN `tabEquipment Asset Assignment` a ON a.operational_asset=s.operational_asset
        INNER JOIN `tabEquipment Registry` e ON e.name=a.equipment
        WHERE s.company=%s AND a.company=%s AND e.company=%s
          AND e.physical_location=%s AND a.removed_on IS NULL
          AND e.status='Active' AND s.status='Active' AND s.next_due<=%s
          AND EXISTS (SELECT 1 FROM `tabUser Permission` p
            WHERE p.user=%s AND p.allow='Department' AND p.for_value=e.department
              AND p.apply_to_all_doctypes=1 AND IFNULL(p.applicable_for,'')='')
        ORDER BY s.name,a.name LIMIT %s FOR UPDATE
        """,(company,company,company,physical_location,end,actor,MAX_REPORT_ROWS+1),as_dict=True)
    require(len(candidates)<=MAX_REPORT_ROWS,"Worklist exceeds 1000 units; narrow the due date or location.")
    equipment=_equipment([row.equipment for row in candidates],company,physical_location,actor)
    from ccpcerp.ccpc_erp.pm_recurrence import MODES, due_on
    output=[]
    for row in candidates:
        eq=equipment[row.equipment]
        current=_locked(SCHEDULE,row.schedule)
        require(current.name==current.schedule_key and current.company==company
                and current.operational_asset==row.operational_asset
                and current.status=="Active" and state.day(current.next_due)<=end,
                "Aircon worklist schedule changed.")
        assignment=_installation(current.operational_asset,row.assignment,eq,company,now)
        require(current.recurrence_mode in MODES and
                (current.recurrence_mode!="Completion Based" or current.recurrence_cycle==0)
                and state.day(current.next_due)==due_on(state.day(current.recurrence_anchor),
                    current.interval_count,current.interval_unit,current.recurrence_cycle),
                "Aircon recurrence drift.")
        sequence=state.integer(current.occurrence_sequence,"sequence",1)
        key="AC-O-"+state.digest(current.schedule_key,sequence)
        require(not frappe.db.exists(OCCURRENCE,key),"Cleaning cycle already recorded.")
        context=ac.worklist_row(current,assignment,eq,as_of=now)
        # Explicit projection: never return raw schedule or user/permission records.
        output.append(dict(schedule=current.name,schedule_key=current.schedule_key,
            operational_asset=context["operational_asset"],company=company,
            equipment=context["equipment"],equipment_asset_assignment=assignment.name,
            equipment_description=eq.equipment_description,
            component_position=assignment.component_position,
            department=context["department"],physical_location=context["physical_location"],
            room=context["room"],status=current.status,interval_count=current.interval_count,
            interval_unit=current.interval_unit,recurrence_mode=current.recurrence_mode,
            occurrence_sequence=sequence,revision=current.revision,
            next_due=state.day(current.next_due).isoformat(),
            last_completion=state.day(current.last_completion).isoformat() if current.last_completion else None))
    groups=ac.due_groups(output,company=company,through=end,locations=[physical_location])
    return dict(company=company,physical_location=physical_location,
        through=end.isoformat(),printed_at=now.isoformat(timespec="seconds"),
        rows=[row for _,group in groups for row in group])


def combined_worklist(*, company, locations, through, room=None):
    """Explicitly authorized buildings; one read context, no occurrence writes."""
    end=state.day(through)
    if type(locations) not in (list,tuple) or not 1<=len(locations)<=25:
        raise ValueError("Select 1 to 25 physical locations")
    selected=[state.text(loc,"physical location") for loc in locations]
    if len(set(selected))!=len(selected):
        raise ValueError("Duplicate physical location")
    room=state.optional_text(room,"room") or None
    rows=[]
    for location in sorted(selected):
        report=due_worklist(company=company,physical_location=location,through=end)
        rows.extend(report["rows"])
        require(len(rows)<=MAX_REPORT_ROWS,"Combined worklist exceeds 1000 units.")
    groups=ac.due_groups(rows,company=company,through=end,locations=selected,room=room)
    return dict(company=company,locations=selected,through=end.isoformat(),
        printed_at=now_datetime().isoformat(timespec="seconds"),room=room,
        rows=[row for _,group in groups for row in group])


def setup_candidates(*, company, physical_location):
    """Supervisor-only selection of currently installed unscheduled physical units."""
    actor=_authority(PLANNER,company,physical_location)
    _indexes()
    _legacy_guard()
    candidates=frappe.db.sql("""
        SELECT a.name AS assignment,a.equipment,a.operational_asset
        FROM `tabEquipment Asset Assignment` a
        INNER JOIN `tabCCPC Operational Asset` u ON u.name=a.operational_asset
        INNER JOIN `tabEquipment Registry` e ON e.name=a.equipment
        WHERE a.company=%s AND u.company=%s AND e.company=%s
          AND e.physical_location=%s AND a.removed_on IS NULL
          AND e.status='Active' AND LOWER(TRIM(u.equipment_type))='aircon'
          AND NOT EXISTS (SELECT 1 FROM `tabCCPC Aircon Schedule` s
              WHERE s.operational_asset=a.operational_asset)
          AND EXISTS (SELECT 1 FROM `tabUser Permission` p
              WHERE p.user=%s AND p.allow='Department' AND p.for_value=e.department
                AND p.apply_to_all_doctypes=1 AND IFNULL(p.applicable_for,'')='')
        ORDER BY a.equipment,a.name LIMIT %s FOR UPDATE
        """,(company,company,company,physical_location,actor,MAX_REPORT_ROWS+1),as_dict=True)
    require(len(candidates)<=MAX_REPORT_ROWS,"Too many unscheduled aircon units; review location scope.")
    equipment=_equipment([row.equipment for row in candidates],company,physical_location,actor)
    now=now_datetime()
    result=[]
    for row in candidates:
        eq=equipment[row.equipment]
        assignment=_installation(row.operational_asset,row.assignment,eq,company,now)
        require(not frappe.db.sql("SELECT name FROM `tabCCPC Aircon Schedule` "
            "WHERE operational_asset=%s FOR UPDATE",(row.operational_asset,)),
            "Aircon schedule changed; reload candidates.")
        result.append(dict(operational_asset=row.operational_asset,equipment=eq.name,
            assignment=assignment.name,description=eq.equipment_description,
            component_position=assignment.component_position,room=eq.get("aircon_room") or None))
    return result
