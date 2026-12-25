"""Prepare native paired credit/debit drafts only; no financial posting."""
from uuid import uuid4

import frappe
from frappe.utils import getdate, get_datetime, nowdate
from erpnext.controllers.sales_and_purchase_return import make_return_doc

from ccpcerp.ccpc_erp.intercompany_billing_correction import _read_billing_correction_context
from ccpcerp.ccpc_erp.intercompany_correction_request import REQUEST, _check_indexes, _request_digest, _digest
from ccpcerp.ccpc_erp.intercompany_billing_authority import require_distinct_billing_review
from ccpcerp.ccpc_erp.intercompany_invoice_drafts import _CORRECTION_DRAFT_TOKEN
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _approved_request(name, *, posting=False):
    initial=frappe.db.get_value(REQUEST,name,["billing_batch","credit_note","debit_note"],as_dict=True)
    _require(bool(initial),"Billing correction request missing.")
    if posting:
        _require(initial.credit_note and initial.debit_note,"Complete correction drafts required.")
    pair={"Sales Invoice":initial.credit_note,"Purchase Invoice":initial.debit_note} if posting else None
    context=_read_billing_correction_context(initial.billing_batch,draft_pair=pair)
    checker=frappe.session.user
    pairs=frappe.conf.get("ccpc_intercompany_correction_draft_review_pairs")
    if type(pairs) is not list or [context["issuing_company"],context["requesting_company"]] not in pairs:
        frappe.throw("Correction draft review is disabled for this Company pair.",frappe.PermissionError)
    _check_indexes()
    indexes=frappe.db.sql("SHOW INDEX FROM `tabCCPC Billing Correction Request`",as_dict=True)
    for field in ("credit_note","debit_note"):
        names={r.Key_name for r in indexes if r.Column_name==field and int(r.Non_unique)==0
               and int(r.Seq_in_index)==1 and r.Sub_part is None}
        _require(any(sum(r.Key_name==key for r in indexes)==1 for key in names),
                 "Required unique correction note index is missing: "+field)
    doc=frappe.get_doc(REQUEST,name,for_update=True)
    _require(doc.status==("Drafted" if posting else "Approved") and doc.docstatus==0
             and ((doc.credit_note,doc.debit_note)==(initial.credit_note,initial.debit_note) if posting
                  else not doc.credit_note and not doc.debit_note)
             and doc.approved_by==checker and doc.approved_at and doc.requested_at,
             "Correction request is not in the required state.")
    require_distinct_billing_review(doc.requested_by,checker)
    _require(doc.name==doc.request_id and doc.owner==doc.requested_by
             and doc.request_digest==_request_digest(doc)
             and get_datetime(doc.approved_at)>=get_datetime(doc.requested_at)
             and doc.approval_digest==_digest(dict(request=doc.name,request_digest=doc.request_digest,
                checker=checker,approved_at=get_datetime(doc.approved_at).isoformat(timespec="microseconds"))),
             "Correction approval fingerprint mismatch.")
    for field,value in (("billing_batch",context["batch"]),("sales_invoice",context["sales_invoice"]),
                        ("purchase_invoice",context["purchase_invoice"]),("issuing_company",context["issuing_company"]),
                        ("requesting_company",context["requesting_company"]),("original_approval_digest",context["approval_digest"])):
        _require(doc.get(field)==value,"Correction approved evidence mismatch: "+field)
    _require(_integer(doc.amount_cents)==context["original_amount_cents"],"Correction amount mismatch.")
    return doc,context


def _check_note(note,original,total,day, *, submitted=False):
    sales=original.doctype=="Sales Invoice"
    party="customer" if sales else "supplier"
    account="debit_to" if sales else "credit_to"
    item_ref="sales_invoice_item" if sales else "purchase_invoice_item"
    item_account="income_account" if sales else "expense_account"
    _require(note.doctype==original.doctype and note.docstatus==(1 if submitted else 0) and note.is_return
             and note.return_against==original.name and note.company==original.company
             and note.get(party)==original.get(party) and note.get(account)==original.get(account)
             and note.currency=="PHP" and _integer(note.conversion_rate,100)==100
             and getdate(note.posting_date)==day and not note.update_stock
             and not note.get("is_paid") and not note.get("taxes") and not note.get("payments")
             and not note.get("advances") and not note.get("taxes_and_charges")
             and not note.get("inter_company_invoice_reference") and not note.get("update_outstanding_for_self"),
             "Correction draft header mismatch.")
    for field in ("net_total","grand_total","base_net_total","base_grand_total"):
        _require(_integer(note.get(field),100)==-total,"Correction draft total mismatch: "+field)
    _require(len(note.items)==len(original.items),"Correction draft row count mismatch.")
    for row,source in zip(note.items,original.items):
        _require(row.get(item_ref)==source.name and row.item_code==source.item_code
                 and row.description==source.description and row.uom==source.uom
                 and row.get(item_account)==source.get(item_account) and row.cost_center==source.cost_center
                 and (sales or row.department==source.department)
                 and _integer(row.qty,1000)==-_integer(source.qty,1000)
                 and _integer(row.rate,100)==_integer(source.rate,100)
                 and _integer(row.net_amount,100)==-_integer(source.net_amount,100)
                 and _integer(row.conversion_factor,100)==_integer(source.conversion_factor,100),
                 "Correction draft source row mismatch.")
    for ledger in (("Stock Ledger Entry",) if submitted else ("GL Entry","Payment Ledger Entry","Stock Ledger Entry")):
        _require(not frappe.db.sql("SELECT name FROM "+chr(96)+"tab"+ledger+chr(96)+
                 " WHERE voucher_type=%s AND voucher_no=%s FOR UPDATE",(note.doctype,note.name)),
                 "Correction draft unexpectedly has ledger evidence.")


def _insert_note(original,total,day):
    # Native mapper intentionally retains its own read/create permission checks.
    note=make_return_doc(original.doctype,original.name)
    note.inter_company_invoice_reference=None
    note.update_stock=0
    note.update_outstanding_for_self=0
    note.posting_date=day
    note.set_posting_time=1
    note.flags["_ccpc_correction_draft_token"]=_CORRECTION_DRAFT_TOKEN
    note.flags["_ccpc_correction_original"]=original.name
    try:
        note.insert(ignore_permissions=True)
    finally:
        note.flags.pop("_ccpc_correction_draft_token",None)
        note.flags.pop("_ccpc_correction_original",None)
    note.reload()
    _check_note(note,original,total,day)
    return note.name


def create_correction_drafts(name,posting_date):
    """Save both exact native non-stock return drafts or neither."""
    doc,context=_approved_request(name)
    sales=frappe.get_doc("Sales Invoice",context["sales_invoice"],for_update=True)
    purchase=frappe.get_doc("Purchase Invoice",context["purchase_invoice"],for_update=True)
    _require(bool(posting_date),"Correction posting date is required.")
    day=getdate(posting_date)
    _require(max(getdate(sales.posting_date),getdate(purchase.posting_date))<=day<=getdate(nowdate()),
             "Correction date must not precede the originals or be in the future.")
    total=context["original_amount_cents"]
    savepoint="ccpc_correction_drafts_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        credit=_insert_note(sales,total,day)
        debit=_insert_note(purchase,total,day)
        frappe.db.set_value(REQUEST,name,dict(status="Drafted",credit_note=credit,debit_note=debit))
        frappe.clear_document_cache(REQUEST,name)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(REQUEST,name)
        raise
    return dict(credit_note=credit,debit_note=debit)
