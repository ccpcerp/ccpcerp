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
    PREPARER_ROLE,CHECKER_ROLE,require_billing_actor,require_named_billing_role,
)
from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError
from ccpcerp.ccpc_erp.linked_return_source import _integer,_require,_billing_quantity_token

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


def _role(actor_role):
    roles={"preparer":PREPARER_ROLE,"checker":CHECKER_ROLE}
    if not isinstance(actor_role,str) or actor_role not in roles:
        frappe.throw("Select a billing role.",frappe.ValidationError)
    return roles[actor_role]


@frappe.whitelist(methods=["POST"])
def list_billing_pairs(actor_role):
    """Return only opted-in directional pairs for both explicit Company grants."""
    role=_role(actor_role)
    actor=require_named_billing_role(role)
    configured=frappe.conf.get(UI_KEY)
    if type(configured) is not list:
        return []
    grants=frappe.db.sql("SELECT for_value FROM `tabUser Permission` WHERE user=%s "
        "AND allow='Company' AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')='' "
        "ORDER BY for_value,name FOR UPDATE",(actor,),as_dict=True)
    allowed={row.for_value for row in grants}
    pairs=set()
    for pair in configured:
        if (type(pair) is list and len(pair)==2 and all(isinstance(c,str) and c and c==c.strip()
                and len(c)<=140 and c in allowed for c in pair) and pair[0]!=pair[1]):
            pairs.add(tuple(pair))
    result=[]
    for issuing,requesting in sorted(pairs):
        # Do not expose obsolete or non-PHP scopes.
        if all(frappe.db.get_value("Company",c,"default_currency")=="PHP" for c in (issuing,requesting)):
            result.append(dict(issuing=issuing,requesting=requesting))
    return result


def _frozen_lines(batch):
    fields=["idx","stock_entry","stock_entry_detail","withdrawal_slip","withdrawal_slip_item",
        "posting_date","item_code","item_name","quantity","stock_uom","frozen_basic_rate",
        "frozen_basic_amount","valuation_rate_snapshot","amount_snapshot","requesting_department",
        "requesting_section","work_for_department","work_for_section","equipment"]
    rows=frappe.get_all(prepare.ITEM,filters=dict(parent=batch.name,parenttype=prepare.BATCH,parentfield="items"),
        fields=fields,order_by="idx asc,name asc",limit_page_length=0)
    _require(len(rows)==_integer(batch.line_count) and len(rows)>0,"Frozen billing line count mismatch.")
    _require(len({row.stock_entry_detail for row in rows})==len(rows),"Duplicate frozen billing source.")
    total=0
    for idx,row in enumerate(rows,1):
        qty=_integer(row.quantity,1000)
        rate=_integer(row.pop("frozen_basic_rate"),100)
        amount=_integer(row.pop("frozen_basic_amount"),100)
        valuation=_integer(row.pop("valuation_rate_snapshot"),100)
        snapshot=_integer(row.pop("amount_snapshot"),100)
        _require(row.idx==idx and bool(row.stock_entry_detail and row.stock_entry and row.withdrawal_slip)
                 and qty>0 and rate>0 and amount*1000==qty*rate
                 and valuation==rate and snapshot==amount,"Frozen billing line arithmetic mismatch.")
        row.update(quantity=_billing_quantity_token(row.quantity),unit_cost_cents=rate,amount_cents=amount,
                   valuation_rate_cents=valuation,valuation_amount_cents=snapshot)
        total+=amount
    _require(total==batch.total_cents,"Frozen billing line total mismatch.")
    return rows


@frappe.whitelist(methods=["POST"])
def get_billing_context(issuing,requesting,month,actor_role):
    _scope(issuing,requesting,_role(actor_role))
    start=get_first_day(_date(month))
    rows=frappe.get_all(prepare.BATCH,filters=dict(issuing_company=issuing,requesting_company=requesting,
        billing_month=start),fields=["name","status","owner","approved_by","line_count","total_amount",
        "sales_invoice","purchase_invoice","review_scope_key"],limit=2)
    if len(rows)>1 or (rows and not rows[0].review_scope_key):
        frappe.throw("Billing scope requires separate review.",frappe.ValidationError)
    result=dict(issuing=issuing,requesting=requesting,month=str(start),currency="PHP",batch=None,correction=None,lines=[])
    if not rows:
        return result
    row=rows[0]
    row.pop("review_scope_key",None)
    row["total_cents"]=_integer(row.pop("total_amount"),100)
    result["batch"]=row
    result["lines"]=_invoke(_frozen_lines,row)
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
