"""Default-deny review endpoints for departmental PM worklists.

All requests are authenticated POSTs. A separate explicit UI scope is required
in addition to the private service's opt-in. No generic document operations.
Frappe owns request commit/rollback; no independent commit or retry.
"""
import json
import frappe
from ccpcerp.ccpc_erp import pm_service as service, pm_state as state
from ccpcerp.ccpc_erp.pm_worklist import due_worklist, _read_authority
from ccpcerp.ccpc_erp.pm_print import render_worklist

UI_KEY = "ccpc_pm_ui_review_scopes"


def _configured():
    service._enabled()
    values = frappe.conf.get(UI_KEY)
    if type(values) is not list:
        return []
    result = []
    for value in values:
        if (type(value) is list and len(value) == 2
                and all(type(x) is str and x and x == x.strip() and len(x) <= 140 for x in value)):
            result.append(tuple(value))
    return sorted(set(result))


def _scope(company, department):
    service._require((company, department) in _configured(), "PM interface scope is disabled.", True)


def _invoke(fn, **args):
    try:
        return fn(**args)
    except (ValueError, TypeError, OverflowError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)


def _boolean(value):
    if type(value) is bool:
        return value
    if type(value) is str and value in ("true", "false"):
        return value == "true"
    frappe.throw("Invalid overdue selection.", frappe.ValidationError)


def _rows(value):
    if type(value) is str:
        service._require(len(value) <= 600000, "Completion request too large.")
        value = json.loads(value)
    return state.validate_selection(value)


@frappe.whitelist(methods=["POST"])
def list_scopes():
    configured = _configured()
    actor = frappe.session.user
    service._require(isinstance(actor, str) and actor and actor == actor.strip()
                     and actor.casefold() not in ("administrator", "guest"),
                     "A named PM user is required.", True)
    users = frappe.db.sql(
        "SELECT name,enabled,user_type FROM `tabUser` WHERE name=%s", (actor,), as_dict=True)
    service._require(len(users) == 1 and users[0].name == actor and users[0].enabled == 1
                     and users[0].user_type == "System User", "An enabled PM user is required.", True)
    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parentfield='roles' "
        "AND parent=%s", (actor,), as_dict=True)
    service._require(bool({service.PLANNER, service.PERFORMER} & {r.role for r in roles}),
                     "Missing PM role.", True)
    grants = frappe.db.sql(
        "SELECT allow,for_value FROM `tabUser Permission` WHERE user=%s "
        "AND allow IN ('Company','Department') AND apply_to_all_doctypes=1 "
        "AND IFNULL(applicable_for,'')=''", (actor,), as_dict=True)
    allowed = {(r.allow, r.for_value) for r in grants}
    result = []
    for company, department in configured:
        if ("Company", company) not in allowed or ("Department", department) not in allowed:
            continue
        dept = frappe.db.get_value("Department", department,
                                   ["name","company","disabled","is_group"], as_dict=True)
        if dept and dept.name == department and dept.company == company and not dept.disabled and not dept.is_group:
            _read_authority(company, department)
            result.append(dict(company=company, department=department))
    return result


@frappe.whitelist(methods=["POST"])
def get_worklist(company, department, category, through, start=None,
                 include_overdue=True, section=None):
    _scope(company, department)
    return _invoke(due_worklist, company=company, department=department,
                   category=category, through=through, start=start or None,
                   include_overdue=_boolean(include_overdue), section=section or None)


@frappe.whitelist(methods=["POST"])
def print_worklist(company, department, category, through, start=None,
                   include_overdue=True, section=None):
    _scope(company, department)
    report = get_worklist(company, department, category, through, start,
                          include_overdue, section)
    return render_worklist(report)


@frappe.whitelist(methods=["POST"])
def save_completions(company, department, category, rows, paper_reference=None):
    _scope(company, department)
    # JSON string transport preserves exact numeric types. Validation is
    # repeated inside the service; actor/date authority is never supplied by UI.
    try:
        selected = _rows(rows)
    except (ValueError, TypeError, OverflowError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)
    return _invoke(service.complete_selected, company=company, department=department,
                   category=category, rows=selected, paper_reference=paper_reference)


@frappe.whitelist(methods=["POST"])
def get_equipment_history(equipment, company, department, category=None,
                          start=None, through=None, before_date=None, before_name=None):
    _scope(company, department)
    from ccpcerp.ccpc_erp.pm_history import equipment_history
    return _invoke(equipment_history, equipment=equipment, company=company,
                   department=department, category=category or None,
                   start=start or None, through=through or None,
                   before_date=before_date or None, before_name=before_name or None)


@frappe.whitelist(methods=["POST"])
def setup_schedule(company, department, details):
    """Initial setup only, with explicit approved lubricant quantity and UOM."""
    _scope(company, department)
    try:
        if type(details) is str:
            service._require(len(details) <= 12000, "Schedule request too large.")
            details = json.loads(details)
        required = {"equipment", "category", "maintenance_point", "task_description",
                    "instruction_reference", "first_due", "earliest_completion",
                    "recurrence_mode", "interval_count", "interval_unit",
                    "planned_quantity", "quantity_uom"}
        optional = {"lubricant", "lubricant_specification"}
        if type(details) is not dict or not required <= details.keys() or details.keys() - required - optional:
            raise ValueError("Invalid initial schedule fields")
        recorded, _, _ = state.quantity(details["planned_quantity"], details["quantity_uom"],
                                        positive=True)
        if not recorded:
            raise ValueError("Enter the approved required lubricant quantity and unit")
    except (ValueError, TypeError, OverflowError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)
    return _invoke(service.create_schedule, company=company, department=department, **details)
