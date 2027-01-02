"""Explicitly scoped Aircon Maintenance Desk endpoints.

No guest access, general DocType CRUD, commits, or automatic role assignment.
Only the separately admitted private services may read or record cleaning.
"""
import json

import frappe
from ccpcerp.ccpc_erp import aircon_service as service, aircon_asset_state as ac, pm_state as state
from ccpcerp.ccpc_erp.aircon_print import render_worklist

UI_KEY = "ccpc_aircon_ui_review_scopes"


def _configured():
    service.require(frappe.conf.get("ccpc_aircon_review_enabled") is True,
                    "Aircon maintenance review is disabled.", True)
    values = frappe.conf.get(UI_KEY)
    service.require(type(values) is list and all(type(v) is list and len(v)==2
        and all(type(x) is str and x and x==x.strip() and len(x)<=140 for x in v)
        for v in values), "Aircon interface is disabled.", True)
    return {tuple(v) for v in values}


def _invoke(fn, **args):
    try:
        return fn(**args)
    except (ValueError, TypeError, OverflowError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)


def _decode(value, limit):
    if type(value) is str:
        if len(value)>limit:
            raise ValueError("Aircon request too large")
        return json.loads(value)
    return value


def _locations(company, locations):
    state.text(company, "company")
    selected = _decode(locations, 12000)
    if type(selected) is not list or not 1<=len(selected)<=25:
        raise ValueError("Select 1 to 25 physical locations")
    selected = [state.text(v,"physical location") for v in selected]
    if len(set(selected))!=len(selected):
        raise ValueError("Duplicate physical location")
    allowed = _configured()
    service.require(all((company,v) in allowed for v in selected),
                    "Aircon interface location is disabled.", True)
    return selected


@frappe.whitelist(methods=["POST"])
def list_scopes():
    allowed = _configured()
    actor = frappe.session.user
    service.require(isinstance(actor,str) and actor and actor==actor.strip()
        and actor.casefold() not in ("administrator","guest"),"A named aircon user is required.",True)
    configured = frappe.conf.get("ccpc_aircon_review_scopes")
    service.require(type(configured) is list and all(type(v) is list and len(v)==3
        and all(type(x) is str and x and x==x.strip() and len(x)<=140 for x in v)
        for v in configured),"Invalid aircon scope configuration.",True)
    result=[]
    for company,location in sorted(allowed):
        if [actor,company,location] not in configured:
            continue
        service._authority((service.PLANNER,service.PERFORMER),company,location)
        result.append(dict(company=company,physical_location=location))
    return result


def _report(company, locations, through, room=None):
    selected = _locations(company,locations)
    return service.combined_worklist(company=company,locations=selected,through=through,room=room or None)


@frappe.whitelist(methods=["POST"])
def get_worklist(company, locations, through, room=None):
    return _invoke(_report,company=company,locations=locations,through=through,room=room)


@frappe.whitelist(methods=["POST"])
def print_worklist(company, locations, through, room=None):
    report = get_worklist(company,locations,through,room)
    return render_worklist(report["rows"],company=report["company"],through=report["through"],
        locations=report["locations"],printed_at=report["printed_at"],room=report["room"])


def _save(company, physical_location, rows, paper_reference=None):
    _locations(company,[physical_location])
    # Validate original input; do not feed normalized rows with quantity/uom
    # back into the stricter private aircon selection contract.
    selected=_decode(rows,600000)
    ac.validate_selection(selected)
    return service.complete_selected(company=company,physical_location=physical_location,
        rows=selected,paper_reference=paper_reference)


@frappe.whitelist(methods=["POST"])
def save_completions(company, physical_location, rows, paper_reference=None):
    return _invoke(_save,company=company,physical_location=physical_location,
        rows=rows,paper_reference=paper_reference)


def _setup(company, physical_location, details):
    _locations(company,[physical_location])
    details=_decode(details,12000)
    required={"equipment","operational_asset","assignment","first_due","earliest_completion",
              "interval_count","interval_unit","recurrence_mode"}
    if type(details) is not dict or set(details)!=required:
        raise ValueError("Invalid initial aircon schedule fields")
    return service.create_schedule(company=company,physical_location=physical_location,**details)


@frappe.whitelist(methods=["POST"])
def setup_schedule(company, physical_location, details):
    return _invoke(_setup,company=company,physical_location=physical_location,details=details)


def _candidates(company, physical_location):
    _locations(company,[physical_location])
    return service.setup_candidates(company=company,physical_location=physical_location)


@frappe.whitelist(methods=["POST"])
def list_setup_candidates(company, physical_location):
    return _invoke(_candidates,company=company,physical_location=physical_location)
