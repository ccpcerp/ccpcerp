"""Durable maker/checker request for full unpaid billing-only correction.

No public API, credit/debit note, stock posting, or internal commit. A later
posting service must revalidate the approved request and original unpaid pair.
"""
import hashlib
import json
import re
from uuid import uuid4

import frappe
from frappe.utils import now_datetime, get_datetime

from ccpcerp.ccpc_erp.intercompany_billing_authority import (
    PREPARER_ROLE, require_billing_actor, require_distinct_billing_review,
)
from ccpcerp.ccpc_erp.intercompany_billing_correction import read_billing_correction_context
from ccpcerp.ccpc_erp.intercompany_batch_prepare import BATCH
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require

REQUEST = "CCPC Billing Correction Request"
_REQUEST_TOKEN = object()


def _digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def _request_digest(doc):
    fields = ("request_id","billing_batch","sales_invoice","purchase_invoice",
              "issuing_company","requesting_company","original_approval_digest",
              "reason","requested_by")
    values = {field:doc.get(field) for field in fields}
    values["amount_cents"] = _integer(doc.amount_cents)
    values["requested_at"] = get_datetime(doc.requested_at).isoformat(timespec="microseconds")
    return _digest(values)


def _check_indexes():
    rows = frappe.db.sql("SHOW INDEX FROM `tabCCPC Billing Correction Request`", as_dict=True)
    for field in ("request_id","billing_batch","sales_invoice","purchase_invoice"):
        names = {row.Key_name for row in rows if row.Column_name==field and int(row.Non_unique)==0
                 and int(row.Seq_in_index)==1 and row.Sub_part is None}
        _require(any(sum(row.Key_name==name for row in rows)==1 for name in names),
                 "Required unique correction index is missing: "+field)


def request_billing_correction(batch_name, request_id, reason):
    """Capture immutable intent; full financial evidence is checked at approval."""
    _require(isinstance(request_id,str) and re.fullmatch(r"[A-Za-z0-9_-]{8,100}",request_id),
             "Invalid correction request identifier.")
    _require(isinstance(reason,str) and reason==reason.strip() and 8<=len(reason)<=500,
             "Correction reason must contain 8 to 500 characters.")
    initial=frappe.db.get_value(BATCH,batch_name,["issuing_company","requesting_company"],as_dict=True)
    _require(initial is not None,"Monthly billing batch missing.")
    issuing,requesting=initial.issuing_company,initial.requesting_company
    maker=require_billing_actor(PREPARER_ROLE,issuing,requesting)
    pairs=frappe.conf.get("ccpc_intercompany_correction_review_pairs")
    if type(pairs) is not list or [issuing,requesting] not in pairs:
        frappe.throw("Billing correction review is disabled for this Company pair.",frappe.PermissionError)
    for company in sorted((issuing,requesting)):
        rows=frappe.db.sql("SELECT name FROM `tabCompany` WHERE name=%s FOR UPDATE",(company,),as_dict=True)
        _require(len(rows)==1 and rows[0].name==company,"Billing Company missing.")
    batch=frappe.get_doc(BATCH,batch_name,for_update=True)
    _require((batch.issuing_company,batch.requesting_company)==(issuing,requesting)
             and batch.status=="Invoiced" and batch.docstatus==0 and batch.review_approval_digest
             and batch.sales_invoice and batch.purchase_invoice,"Invoiced billing pair required.")
    total=_integer(batch.total_amount,100)
    _require(0<total<=2147483647,"Correction amount outside supported range.")
    require_distinct_billing_review(maker,batch.approved_by)
    _check_indexes()
    existing=frappe.db.sql("SELECT name FROM `tabCCPC Billing Correction Request` WHERE "
        "request_id=%s OR billing_batch=%s OR sales_invoice=%s OR purchase_invoice=%s ORDER BY name FOR UPDATE",
        (request_id,batch.name,batch.sales_invoice,batch.purchase_invoice))
    _require(not existing,"Billing correction request already exists.")
    # Preliminary header evidence only; approval revalidates actual GL/PLE.
    for dt,name,company in (("Sales Invoice",batch.sales_invoice,issuing),
                            ("Purchase Invoice",batch.purchase_invoice,requesting)):
        doc=frappe.get_doc(dt,name,for_update=True)
        _require(doc.docstatus==1 and doc.company==company and not doc.is_return
                 and _integer(doc.outstanding_amount,100)==total,
                 "Correction requires an unpaid submitted invoice pair.")
    doc=frappe.get_doc(dict(doctype=REQUEST,request_id=request_id,billing_batch=batch.name,
        sales_invoice=batch.sales_invoice,purchase_invoice=batch.purchase_invoice,
        issuing_company=issuing,requesting_company=requesting,amount_cents=total,
        original_approval_digest=batch.review_approval_digest,reason=reason,
        requested_by=maker,requested_at=now_datetime(),status="Requested"))
    doc.request_digest=_request_digest(doc)
    savepoint="ccpc_correction_request_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    doc.flags["_ccpc_correction_request_token"]=_REQUEST_TOKEN
    try:
        doc.insert(ignore_permissions=True)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(REQUEST,request_id)
        raise
    finally:
        doc.flags.pop("_ccpc_correction_request_token",None)
    return doc.name


def approve_billing_correction(name):
    """Original Finance checker revalidates the entire unpaid pair, then signs intent."""
    initial=frappe.db.get_value(REQUEST,name,["billing_batch"],as_dict=True)
    _require(initial is not None,"Billing correction request missing.")
    context=read_billing_correction_context(initial.billing_batch)
    checker=frappe.session.user
    doc=frappe.get_doc(REQUEST,name,for_update=True)
    _require(doc.name==doc.request_id and doc.billing_batch==context["batch"]
             and doc.sales_invoice==context["sales_invoice"] and doc.purchase_invoice==context["purchase_invoice"]
             and doc.issuing_company==context["issuing_company"]
             and doc.requesting_company==context["requesting_company"]
             and _integer(doc.amount_cents)==context["original_amount_cents"]
             and doc.original_approval_digest==context["approval_digest"],
             "Correction request no longer matches original billing evidence.")
    _require(doc.status=="Requested" and doc.docstatus==0 and not doc.approved_by
             and not doc.approved_at and not doc.approval_digest,"Only an unapproved correction request is eligible.")
    require_distinct_billing_review(doc.requested_by,checker)
    _require(doc.owner==doc.requested_by and doc.request_digest==_request_digest(doc),
             "Correction request fingerprint mismatch.")
    now=now_datetime()
    _require(get_datetime(now)>=get_datetime(doc.requested_at),"Correction approval precedes request.")
    digest=_digest(dict(request=doc.name,request_digest=doc.request_digest,checker=checker,
                        approved_at=get_datetime(now).isoformat(timespec="microseconds")))
    frappe.db.set_value(REQUEST,name,dict(status="Approved",approved_by=checker,
                                         approved_at=now,approval_digest=digest))
    frappe.clear_document_cache(REQUEST,name)
    return digest
