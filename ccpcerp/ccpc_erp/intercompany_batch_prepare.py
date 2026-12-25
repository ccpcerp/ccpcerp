"""Internal controlled monthly draft preparation; no approval, invoice or cancellation.

Opt-in is separate from the issue scope. The caller owns commit/rollback.
Only the review insert path may bypass the legacy disabled billing controller.
"""
import hashlib
import json

import frappe
from frappe.utils import getdate, get_first_day, get_last_day

from ccpcerp.ccpc_erp.intercompany_billing_authority import PREPARER_ROLE, CHECKER_ROLE, require_billing_actor
from ccpcerp.ccpc_erp.intercompany_billing_source import _read_billing_source
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require

BATCH = "Intercompany Material Billing Batch"
ITEM = "Intercompany Material Billing Item"


def _scope(issuing, requesting, month, *, claimed_batch=None):
    require_billing_actor(CHECKER_ROLE if claimed_batch is not None else PREPARER_ROLE, issuing, requesting)
    pairs = frappe.conf.get("ccpc_intercompany_batch_review_pairs")
    if type(pairs) is not list or [issuing, requesting] not in pairs:
        frappe.throw("Monthly billing preparation review is disabled for this Company pair.", frappe.PermissionError)
    _require(bool(month), "Billing month is required.")
    start = get_first_day(getdate(month))
    end = get_last_day(start)
    _require(start <= get_first_day(getdate()), "Future billing month is not supported.")
    for company in sorted((issuing, requesting)):
        rows = frappe.db.sql("SELECT name,default_currency FROM `tabCompany` WHERE name=%s FOR UPDATE",
                             (company,), as_dict=True)
        _require(len(rows)==1 and rows[0].name==company and rows[0].default_currency=="PHP",
                 "Both billing Companies must use PHP.")
    key = hashlib.sha256(json.dumps([issuing, requesting, str(start)], ensure_ascii=False,
                                   separators=(",", ":")).encode("utf-8")).hexdigest()
    for dt, field in ((BATCH,"review_scope_key"),(ITEM,"stock_entry_detail")):
        indexes = frappe.db.sql("SHOW INDEX FROM "+chr(96)+"tab"+dt+chr(96), as_dict=True)
        unique_names = {r.Key_name for r in indexes if int(r.Non_unique)==0 and r.Column_name==field
                        and int(r.Seq_in_index)==1 and r.Sub_part is None}
        _require(any(sum(r.Key_name==name for r in indexes)==1 for name in unique_names),
                 "Required unique billing index is missing: "+field)
    existing = frappe.db.sql(
        "SELECT name FROM `tabIntercompany Material Billing Batch` "
        "WHERE issuing_company=%s AND requesting_company=%s AND billing_month=%s FOR UPDATE",
        (issuing,requesting,start), as_dict=True)
    if claimed_batch is None:
        _require(not existing, "Monthly billing batch already exists; reuse requires separate correction policy.")
    else:
        _require(len(existing)==1 and existing[0].name==claimed_batch, "Persisted monthly billing scope mismatch.")
    return start,end,key


def _rows(issuing, requesting, start, end, *, claimed_batch=None):
    # Include every submitted linked Material Issue in the period. An invalid
    # candidate blocks the entire batch, never silently excludes it.
    candidates = frappe.db.sql(
        "SELECT s.name AS voucher,s.withdrawal_slip AS slip,d.name AS row "
        "FROM `tabStock Entry` s JOIN `tabWithdrawal Slip` w ON w.name=s.withdrawal_slip "
        "LEFT JOIN `tabStock Entry Detail` d ON d.parent=s.name AND d.parenttype='Stock Entry' "
        "WHERE s.docstatus=1 AND s.purpose='Material Issue' AND s.company=%s "
        "AND w.requesting_company=%s AND s.posting_date BETWEEN %s AND %s "
        "ORDER BY w.name,s.name,d.name FOR UPDATE",
        (issuing,requesting,start,end),as_dict=True)
    _require(bool(candidates), "No posted cross-company materials in this billing month.")
    result=[]
    for candidate in candidates:
        source=_read_billing_source(candidate.slip,candidate.voucher,candidate.row,
                                    issuing,requesting,start,end,claimed_batch=claimed_batch)
        details=frappe.db.sql(
            "SELECT withdrawal_slip_item,item_name,stock_uom FROM `tabStock Entry Detail` "
            "WHERE name=%s AND parent=%s FOR UPDATE",(source.row,source.voucher),as_dict=True)
        headers=frappe.db.sql("SELECT posting_time FROM `tabStock Entry` WHERE name=%s FOR UPDATE",
                              (source.voucher,),as_dict=True)
        slips=frappe.db.sql("SELECT section,work_for_section,equipment FROM `tabWithdrawal Slip` "
                            "WHERE name=%s FOR UPDATE",(source.slip,),as_dict=True)
        _require(len(details)==len(headers)==len(slips)==1,"Billing source snapshot missing.")
        d,h,w=details[0],headers[0],slips[0]
        result.append(dict(stock_entry=source.voucher,stock_entry_detail=source.row,
            withdrawal_slip=source.slip,withdrawal_slip_item=d.withdrawal_slip_item,
            posting_date=source.posting_date,posting_time=h.posting_time,item_code=source.item,
            item_name=d.item_name,stock_uom=d.stock_uom,quantity=float(source.quantity),
            frozen_basic_rate=source.unit_cost_cents/100,frozen_basic_amount=source.cost_cents/100,
            valuation_rate_snapshot=source.unit_cost_cents/100,amount_snapshot=source.cost_cents/100,
            requesting_department=source.requesting_department,requesting_section=w.section,
            work_for_department=source.issuing_department,work_for_section=w.work_for_section,
            equipment=w.equipment))
    return result


def validate_review_insert(doc):
    """Validate trusted insert against freshly locked source rows, not caller data."""
    start,end,key=_scope(doc.issuing_company,doc.requesting_company,doc.billing_month)
    _require(doc.status=="Draft" and doc.docstatus==0 and doc.review_scope_key==key
             and getdate(doc.period_start)==start and getdate(doc.period_end)==end,
             "Controlled draft scope mismatch.")
    expected=_rows(doc.issuing_company,doc.requesting_company,start,end)
    _validate_rows(doc,expected)


def _validate_rows(doc, expected):
    _require(len(doc.items or [])==len(expected),"Monthly billing source membership mismatch.")
    numeric={"quantity":1000,"frozen_basic_rate":100,"frozen_basic_amount":100,
             "valuation_rate_snapshot":100,"amount_snapshot":100}
    for row,values in zip(doc.items,expected):
        for field,value in values.items():
            actual=row.get(field)
            if field in numeric:
                matches=_integer(actual,numeric[field])==_integer(value,numeric[field])
            else:
                matches=str(actual or "")==str(value or "")
            _require(matches,"Controlled billing snapshot mismatch: "+field)


def prepare_monthly_batch(issuing, requesting, month):
    """Create one frozen Draft, with all eligible month rows and durable claims."""
    from ccpcerp.ccpc_erp.doctype.intercompany_material_billing_batch.intercompany_material_billing_batch import _REVIEW_INSERT_TOKEN
    start,end,key=_scope(issuing,requesting,month)
    rows=_rows(issuing,requesting,start,end)
    doc=frappe.get_doc(dict(doctype=BATCH,issuing_company=issuing,requesting_company=requesting,
        billing_month=start,period_start=start,period_end=end,status="Draft",
        review_scope_key=key,items=rows))
    doc.flags["_ccpc_billing_review_insert"]=_REVIEW_INSERT_TOKEN
    try:
        doc.insert(ignore_permissions=True)
    finally:
        doc.flags.pop("_ccpc_billing_review_insert",None)
    _require(doc.line_count==len(rows) and _integer(doc.total_amount,100)==
             sum(_integer(row["frozen_basic_amount"],100) for row in rows),
             "Persisted draft totals mismatch.")
    return doc.name
