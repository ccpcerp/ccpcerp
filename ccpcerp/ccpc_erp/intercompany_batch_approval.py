"""Internal independent review of a closed monthly billing draft.

Approval records evidence only; invoices, cancellation and rebilling remain
disabled. This bounded transition intentionally does not call legacy invoice
workflow methods. Caller owns the database transaction; no internal commit.
"""
import hashlib
import json

import frappe
from frappe.utils import getdate, now_datetime

from ccpcerp.ccpc_erp.intercompany_billing_authority import (
    CHECKER_ROLE, require_billing_actor, require_distinct_billing_review,
)
from ccpcerp.ccpc_erp.intercompany_batch_prepare import BATCH, _scope, _rows, _validate_rows
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require, _billing_quantity_token


def approve_monthly_batch(name):
    """Revalidate a persisted draft and record independent approval atomically."""
    initial=frappe.db.get_value(BATCH,name,["issuing_company","requesting_company","billing_month"],as_dict=True)
    _require(initial is not None, "Monthly billing batch missing.")
    issuing,requesting=initial.issuing_company,initial.requesting_company
    checker=require_billing_actor(CHECKER_ROLE,issuing,requesting)
    pairs=frappe.conf.get("ccpc_intercompany_approval_review_pairs")
    if type(pairs) is not list or [issuing,requesting] not in pairs:
        frappe.throw("Monthly billing approval review is disabled for this Company pair.",frappe.PermissionError)
    start,end,key=_scope(issuing,requesting,initial.billing_month,claimed_batch=name)
    doc=frappe.get_doc(BATCH,name,for_update=True)
    _require((doc.issuing_company,doc.requesting_company,getdate(doc.billing_month))==(issuing,requesting,start)
             and doc.review_scope_key==key and getdate(doc.period_start)==start
             and getdate(doc.period_end)==end, "Persisted monthly billing scope mismatch.")
    _require(doc.status=="Draft" and doc.docstatus==0, "Only a controlled Draft may be independently approved.")
    require_distinct_billing_review(doc.owner,checker)
    _require(not any(doc.get(field) for field in (
        "approved_by","approved_on","finalized_by","finalized_on","last_refreshed_on",
        "sales_invoice","purchase_invoice","review_approval_digest")),
        "Draft already contains approval or invoice evidence.")
    now=now_datetime()
    _require(getdate(now)>end, "Billing month must end before independent approval.")
    expected=_rows(issuing,requesting,start,end,claimed_batch=name)
    _validate_rows(doc,expected)
    total=sum(_integer(row["frozen_basic_amount"],100) for row in expected)
    _require(_integer(doc.line_count)==len(expected) and _integer(doc.total_amount,100)==total,
             "Persisted draft totals mismatch.")
    digest=approval_digest(name,key,doc.owner,checker,now,total,expected)
    # The header and child rows are already locked. Update only the approval
    # audit fields and status; the legacy controller still denies direct saves,
    # invoice methods and deletion. Do not rewrite any frozen child row.
    values=dict(status="Approved",finalized_by=checker,finalized_on=now,
                approved_by=checker,approved_on=now,review_approval_digest=digest)
    frappe.db.set_value(BATCH,name,values)
    frappe.clear_document_cache(BATCH,name)
    return digest


def approval_digest(name,key,maker,checker,approved_on,total,expected):
    # Hash the exact verified frozen source membership and values. Monetary
    # values are canonical integer cents, not floating point JSON numbers.
    numeric={"frozen_basic_rate":100,"frozen_basic_amount":100,
             "valuation_rate_snapshot":100,"amount_snapshot":100}
    payload={
        "batch":name,"scope":key,"maker":maker,"checker":checker,
        "approved_on":str(approved_on),"total_cents":total,
        "rows":[{field:(_billing_quantity_token(value) if field=="quantity" else
                        _integer(value,numeric[field]) if field in numeric else str(value or ""))
                 for field,value in row.items()} for row in expected],
    }
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,
                                     separators=(",",":")).encode("utf-8")).hexdigest()
