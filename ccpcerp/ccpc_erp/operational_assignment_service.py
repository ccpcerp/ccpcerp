"""Private operational registry and atomic component assignment candidate.

No whitelist, independent commit, financial transaction or historical rewrite.
Only a named, explicitly scoped existing System Manager may use these review
services. User-facing admission and permission policy remain separate review.
"""
from uuid import uuid4

import frappe
from frappe.utils import now_datetime

from ccpcerp.ccpc_erp import operational_asset_state as master
from ccpcerp.ccpc_erp import operational_assignment_state as occupancy
from ccpcerp.ccpc_erp.pm_state import text
from ccpcerp.ccpc_erp.doctype.ccpc_operational_asset.ccpc_operational_asset import TOKEN as MASTER_TOKEN
from ccpcerp.ccpc_erp.doctype.equipment_asset_assignment.equipment_asset_assignment import OPERATIONAL_TOKEN

UNIT = "CCPC Operational Asset"
ASSIGNMENT = "Equipment Asset Assignment"
TABLES = {dt: "tab" + dt for dt in ("User", "Company", "Department",
          "Equipment Registry", "Asset", UNIT, ASSIGNMENT)}
MAX_OPERATIONS = 50


def require(ok, message, permission=False):
    if not ok:
        frappe.throw(message, frappe.PermissionError if permission else frappe.ValidationError)


def locked(dt, name):
    rows = frappe.db.sql("SELECT * FROM `" + TABLES[dt] + "` WHERE name=%s FOR UPDATE",
                         (name,), as_dict=True)
    require(len(rows) == 1 and rows[0].name == name, "Missing exact operational asset context.")
    return rows[0]


def grant(actor, kind, value):
    rows = frappe.db.sql(
        "SELECT for_value FROM `tabUser Permission` WHERE user=%s AND allow=%s "
        "AND for_value=%s AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')='' "
        "ORDER BY name FOR UPDATE", (actor, kind, value), as_dict=True)
    require(any(r.for_value == value for r in rows), "Missing explicit operational asset scope.", True)


def authority(company):
    require(frappe.conf.get("ccpc_operational_asset_review_enabled") is True,
            "Operational Asset review is disabled.", True)
    actor = text(frappe.session.user, "named user")
    company = text(company, "company")
    require(actor.casefold() not in ("administrator", "guest"), "Named user required.", True)
    scopes = frappe.conf.get("ccpc_operational_asset_review_scopes")
    require(type(scopes) is list and all(type(r) is list and len(r) == 2
            and all(type(v) is str and v and v.strip() == v and len(v) <= 140 for v in r)
            for r in scopes) and [actor, company] in scopes,
            "Operational Asset company scope not enabled for user.", True)
    user = locked("User", actor)
    require(user.enabled == 1 and user.user_type == "System User", "Enabled System User required.", True)
    roles = frappe.db.sql("SELECT role FROM `tabHas Role` WHERE parenttype='User' AND "
                          "parentfield='roles' AND parent=%s ORDER BY role,name FOR UPDATE",
                          (actor,), as_dict=True)
    require("System Manager" in {r.role for r in roles},
            "Explicit System Manager role required for review.", True)
    grant(actor, "Company", company)
    locked("Company", company)
    return actor


def native_permission(dt, name, actor, ptype):
    doc = frappe.get_doc(dt, name, for_update=True)
    require(frappe.has_permission(dt, ptype=ptype, doc=doc, user=actor, throw=False),
            "Native document permission required.", True)


def atomic(work):
    marker = "ccpc_operational_" + uuid4().hex
    frappe.db.savepoint(marker)
    try:
        return work()
    except Exception:
        frappe.db.rollback(save_point=marker)
        raise


def write(doc, *, insert, flag, token):
    doc.flags[flag] = token
    try:
        if insert:
            doc.insert(ignore_permissions=True)
        else:
            doc.save(ignore_permissions=True)
    finally:
        doc.flags.pop(flag, None)
    return doc


def require_unique(dt, field):
    rows = frappe.db.sql("SHOW INDEX FROM `" + TABLES[dt] + "`", as_dict=True)
    keys = {r.Key_name for r in rows if r.Column_name == field and
            int(r.Non_unique) == 0 and int(r.Seq_in_index) == 1 and r.Sub_part is None}
    require(any(sum(r.Key_name == key for r in rows) == 1 for key in keys),
            "Required operational asset unique index is missing.")


def create_operational_asset(values):
    values = master.identity(values)

    def work():
        actor = authority(values["company"])
        require_unique(UNIT, "asset_id")
        require_unique(UNIT, "native_asset")
        reference = None
        if values["native_asset"]:
            reference = locked("Asset", values["native_asset"])
            native_permission("Asset", reference.name, actor, "read")
        master.check_native_reference(values, reference)
        require(not frappe.db.sql("SELECT name FROM `tabCCPC Operational Asset` "
                                 "WHERE asset_id=%s FOR UPDATE", (values["asset_id"],)),
                "Operational Asset ID already exists.")
        if reference is not None:
            require(not frappe.db.sql("SELECT name FROM `tabCCPC Operational Asset` "
                                     "WHERE native_asset=%s FOR UPDATE", (reference.name,)),
                    "Financial Asset already linked to an operational identity.")
        doc = write(frappe.get_doc(dict(doctype=UNIT, **values)), insert=True,
                    flag="_ccpc_operational_asset_token", token=MASTER_TOKEN)
        require(doc.name == values["asset_id"], "Unexpected operational asset identity.")
        return doc.name
    return atomic(work)


def selection(close, install, reason):
    if type(close) is not list or type(install) is not list or not 1 <= len(close)+len(install) <= MAX_OPERATIONS:
        raise ValueError("Select 1 to 50 assignment operations")
    closed = [text(n, "assignment") for n in close]
    if len(set(closed)) != len(closed):
        raise ValueError("Duplicate assignment closure")
    prepared = []
    for row in install:
        if type(row) is not dict or set(row) != {"equipment","operational_asset","component_position"}:
            raise ValueError("Invalid installation fields")
        prepared.append({k:text(v,k) for k,v in row.items()})
    if len({r["operational_asset"] for r in prepared}) != len(prepared):
        raise ValueError("Duplicate physical asset selection")
    if len({(r["equipment"],occupancy.component_key(r["component_position"])) for r in prepared}) != len(prepared):
        raise ValueError("Duplicate component position selection")
    return sorted(closed), sorted(prepared, key=lambda r:(r["equipment"],r["operational_asset"])), text(reason,"movement reason",2000)


def apply_movement(*, company, close, install, reason):
    """Close and install in one transaction at actual service time.

    Initial installation, removal, replacement and swap use one timestamp.
    Historical/backdated entry is deliberately not accepted in this first service.
    """
    closed, installs, reason = selection(close, install, reason)

    def work():
        actor = authority(company)
        hints = {}
        for name in closed:
            rows = frappe.db.sql("SELECT name,equipment,operational_asset,asset,company "
                                "FROM `tabEquipment Asset Assignment` WHERE name=%s", (name,), as_dict=True)
            require(len(rows)==1 and rows[0].name==name and rows[0].operational_asset
                    and rows[0].company==company, "Only exact operational assignments may be closed.")
            hints[name] = rows[0]
        eq_names = sorted({r["equipment"] for r in installs} | {r.equipment for r in hints.values()})
        unit_names = sorted({r["operational_asset"] for r in installs} | {r.operational_asset for r in hints.values()})
        # Shared order with legacy assignment creation: Equipment before Asset.
        # Old native-only closure follows its existing behavior; actual race
        # behavior with the new service still requires native testing.
        equipment = {name:locked("Equipment Registry",name) for name in eq_names}
        for name, eq in equipment.items():
            require(eq.company==company, "Equipment belongs to another company.")
            dept_name = text(eq.department, "department")
            grant(actor, "Department", dept_name)
            dept = locked("Department", dept_name)
            require(dept.company==company and not dept.disabled and not dept.is_group,
                    "Invalid equipment department.")
            native_permission("Equipment Registry", name, actor, "write")
        units = {name:locked(UNIT,name) for name in unit_names}
        for name, unit in units.items():
            require(unit.asset_id==name and unit.company==company, "Invalid operational asset identity.")
        aliases = sorted({r.native_asset for r in units.values() if r.native_asset})
        references = {name:locked("Asset",name) for name in aliases}
        for name in aliases:
            native_permission("Asset",name,actor,"read")
        for unit in units.values():
            master.check_native_reference(unit, references.get(unit.native_asset))
        # Complete relevant history, including native alias and legacy
        # singleton rows, with current locking reads. No snapshot-only check.
        clauses, args = [], []
        for column, names in (("equipment", eq_names),("operational_asset", unit_names),("asset", aliases)):
            if names:
                clauses.append("`"+column+"` IN ("+",".join(["%s"]*len(names))+")")
                args.extend(names)
        history = frappe.db.sql("SELECT * FROM `tabEquipment Asset Assignment` WHERE "
                                +" OR ".join(clauses)+" ORDER BY name FOR UPDATE", tuple(args), as_dict=True)
        by_name = {r.name:r for r in history}
        effective = now_datetime()
        for name in closed:
            row = by_name.get(name)
            hint = hints[name]
            require(row is not None and row.company==company and row.operational_asset==hint.operational_asset
                    and row.equipment==hint.equipment and not row.removed_on
                    and (row.asset or None)==(units[row.operational_asset].native_asset or None)
                    and occupancy.timestamp(row.installed_on)<effective,
                    "Assignment already closed or changed; reload before movement.")
            doc = frappe.get_doc(ASSIGNMENT,name,for_update=True)
            doc.removed_on = effective
            doc.removal_reason = reason
            write(doc,insert=False,flag="_ccpc_operational_assignment_token",token=OPERATIONAL_TOKEN)
            row.removed_on = effective
        created = []
        for row in installs:
            unit = units[row["operational_asset"]]
            candidate = dict(row, company=company, asset=unit.native_asset or None,
                             installed_on=effective, removed_on=None, remarks=reason)
            candidate = occupancy.validate_assignment(candidate, history,
                        equipment=equipment[row["equipment"]], unit=unit, as_of=effective)
            doc = write(frappe.get_doc(dict(doctype=ASSIGNMENT,**candidate)), insert=True,
                        flag="_ccpc_operational_assignment_token",token=OPERATIONAL_TOKEN)
            history.append(dict(candidate,name=doc.name))
            created.append(doc.name)
        return dict(closed=closed, installed=created, effective_on=str(effective))
    return atomic(work)
