"""Explicit opt-in Desk interface to reviewed intercompany billing operations.

POST only; existing services retain their own authority, locks and evidence
checks. Frappe owns request commit/rollback. No generic document mutation,
client-provided monetary values, or implicit activation of legacy billing.
"""
import re

import frappe
from frappe.utils import getdate,get_first_day
from ccpcerp.ccpc_erp import intercompany_batch_prepare as prepare
from ccpcerp.ccpc_erp import intercompany_batch_approval as approval
from ccpcerp.ccpc_erp import intercompany_invoice_drafts as drafts
from ccpcerp.ccpc_erp import intercompany_invoice_posting as posting
from ccpcerp.ccpc_erp import intercompany_correction_request as requests
from ccpcerp.ccpc_erp import intercompany_correction_drafts as corrections
from ccpcerp.ccpc_erp import intercompany_correction_posting as correction_posting
from ccpcerp.ccpc_erp.intercompany_billing_authority import (
    PREPARER_ROLE,CHECKER_ROLE,require_billing_actor,
)
from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError
from ccpcerp.ccpc_erp.linked_return_source import _integer

UI_KEY="ccpc_intercompany_ui_review_pairs"


def _name(value):
    if not isinstance(value,str) or not value or len(value)>140 or value!=value.strip():
        frappe.throw("A valid document identifier is required.",frappe.ValidationError)
    return value


def _date(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        frappe.throw("A date in YYYY-MM-DD format is required.",frappe.ValidationError)
    try:
        return getdate(value)
    except (ValueError,TypeError):
        frappe.throw("Invalid date.",frappe.ValidationError)


def _scope(issuing,requesting,role):
    issuing,requesting=_name(issuing),_name(requesting)
    require_billing_actor(role,issuing,requesting)
    pairs=frappe.conf.get(UI_KEY)
    if type(pairs) is not list or [issuing,requesting] not in pairs:
        frappe.throw("Intercompany billing interface review is disabled for this Company pair.",frappe.PermissionError)


def _batch_scope(name,role):
    row=frappe.db.get_value(prepare.BATCH,_name(name),["issuing_company","requesting_company"],as_dict=True)
    if not row:
        frappe.throw("Billing batch is not available.",frappe.PermissionError)
    _scope(row.issuing_company,row.requesting_company,role)


def _request_scope(name):
    batch=frappe.db.get_value(requests.REQUEST,_name(name),"billing_batch")
    if not batch:
        frappe.throw("Billing correction request is not available.",frappe.PermissionError)
    _batch_scope(batch,CHECKER_ROLE)


def _invoke(service,*args):
    try:
        return service(*args)
    except ReturnPolicyError as exc:
        frappe.throw(str(exc),frappe.ValidationError)


@frappe.whitelist(methods=["POST"])
def get_billing_context(issuing,requesting,month,actor_role):
    roles={"preparer":PREPARER_ROLE,"checker":CHECKER_ROLE}
    if not isinstance(actor_role,str) or actor_role not in roles:
        frappe.throw("Select a billing role.",frappe.ValidationError)
    _scope(issuing,requesting,roles[actor_role])
    start=get_first_day(_date(month))
    rows=frappe.get_all(prepare.BATCH,filters=dict(issuing_company=issuing,requesting_company=requesting,
        billing_month=start),fields=["name","status","owner","approved_by","line_count","total_amount",
        "sales_invoice","purchase_invoice","review_scope_key"],limit=2)
    if len(rows)>1 or (rows and not rows[0].review_scope_key):
        frappe.throw("Billing scope requires separate review.",frappe.ValidationError)
    result=dict(issuing=issuing,requesting=requesting,month=str(start),currency="PHP",batch=None,correction=None)
    if not rows:
        return result
    row=rows[0]
    row.pop("review_scope_key",None)
    row["total_cents"]=_integer(row.pop("total_amount"),100)
    result["batch"]=row
    if frappe.db.table_exists(requests.REQUEST):
        records=frappe.get_all(requests.REQUEST,filters={"billing_batch":row.name},
            fields=["name","status","requested_by","approved_by","posted_by","amount_cents",
                    "reason","credit_note","debit_note"],limit=2)
        if len(records)>1:
            frappe.throw("Correction scope requires separate review.",frappe.ValidationError)
        if records:
            result["correction"]=records[0]
    return result


@frappe.whitelist(methods=["POST"])
def prepare_batch(issuing,requesting,month):
    _scope(issuing,requesting,PREPARER_ROLE)
    return dict(name=_invoke(prepare.prepare_monthly_batch,issuing,requesting,_date(month)))


@frappe.whitelist(methods=["POST"])
def approve_batch(name):
    _batch_scope(name,CHECKER_ROLE)
    _invoke(approval.approve_monthly_batch,name)
    return dict(name=name,status="Approved")


@frappe.whitelist(methods=["POST"])
def create_invoice_drafts(name):
    _batch_scope(name,CHECKER_ROLE)
    return _invoke(drafts.create_paired_invoice_drafts,name)


@frappe.whitelist(methods=["POST"])
def post_invoices(name):
    _batch_scope(name,CHECKER_ROLE)
    return _invoke(posting.submit_paired_invoices,name)


@frappe.whitelist(methods=["POST"])
def request_correction(name,request_id,reason):
    _batch_scope(name,PREPARER_ROLE)
    return dict(name=_invoke(requests.request_billing_correction,name,request_id,reason))


@frappe.whitelist(methods=["POST"])
def approve_correction(name):
    _request_scope(name)
    _invoke(requests.approve_billing_correction,name)
    return dict(name=name,status="Approved")


@frappe.whitelist(methods=["POST"])
def create_correction_drafts(name,posting_date):
    _request_scope(name)
    return _invoke(corrections.create_correction_drafts,name,_date(posting_date))


@frappe.whitelist(methods=["POST"])
def post_correction(name):
    _request_scope(name)
    return _invoke(correction_posting.submit_correction_pair,name)
