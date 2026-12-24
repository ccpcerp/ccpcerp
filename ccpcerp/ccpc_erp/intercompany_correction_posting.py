"""Atomic native non-stock full correction of one approved unpaid invoice pair."""
from collections import defaultdict
from uuid import uuid4

import frappe
from frappe.utils import getdate, nowdate, now_datetime

from ccpcerp.ccpc_erp.intercompany_correction_drafts import _approved_request, _check_note
from ccpcerp.ccpc_erp.intercompany_correction_request import REQUEST
from ccpcerp.ccpc_erp.intercompany_invoice_drafts import _CORRECTION_POST_TOKEN
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _rows(table, invoice):
    return frappe.db.sql("SELECT * FROM "+chr(96)+"tab"+table+chr(96)+
        " WHERE voucher_type=%s AND voucher_no=%s ORDER BY name FOR UPDATE",
        (invoice.doctype,invoice.name),as_dict=True)


def _gl_totals(rows, invoice, *, reversal=False, original=None):
    sales=invoice.doctype=="Sales Invoice"
    party_account=invoice.debit_to if sales else invoice.credit_to
    party=invoice.customer if sales else invoice.supplier
    account_type="Customer" if sales else "Supplier"
    totals=defaultdict(lambda:[0,0])
    _require(bool(rows),"Correction GL evidence missing.")
    for row in rows:
        debit,credit=_integer(row.debit,100),_integer(row.credit,100)
        _require(not row.is_cancelled and row.company==invoice.company and row.account_currency=="PHP"
                 and debit>=0 and credit>=0 and bool(debit)!=bool(credit)
                 and debit==_integer(row.debit_in_account_currency,100)
                 and credit==_integer(row.credit_in_account_currency,100),
                 "Correction GL currency, status or sign mismatch.")
        if row.account==party_account:
            _require(row.party_type==account_type and row.party==party
                     and row.against_voucher_type==invoice.doctype
                     and row.against_voucher==(original.name if reversal else invoice.name),
                     "Correction GL party or allocation mismatch.")
        else:
            _require(not row.party,"Unexpected correction GL party.")
        key=(row.account,row.party_type or "",row.party or "",row.cost_center or "",
             row.department or "",row.project or "",row.finance_book or "")
        totals[key][0]+=debit
        totals[key][1]+=credit
    return dict(totals)


def _verify_payment(original,note,total,before):
    old=_rows("Payment Ledger Entry",original)
    _require(old==before,"Original Payment Ledger evidence changed.")
    rows=_rows("Payment Ledger Entry",note)
    sales=original.doctype=="Sales Invoice"
    account=original.debit_to if sales else original.credit_to
    party=original.customer if sales else original.supplier
    _require(bool(rows),"Correction Payment Ledger missing.")
    amount=0
    for row in rows:
        cents=_integer(row.amount,100)
        _require(row.company==original.company and row.account==account
                 and row.account_type==("Receivable" if sales else "Payable")
                 and row.party_type==("Customer" if sales else "Supplier") and row.party==party
                 and row.against_voucher_type==original.doctype and row.against_voucher_no==original.name
                 and row.account_currency=="PHP" and row.docstatus==1 and not row.delinked
                 and cents<0 and cents==_integer(row.amount_in_account_currency,100),
                 "Correction Payment Ledger identity or amount mismatch.")
        amount+=cents
    allocated=frappe.db.sql("SELECT name FROM `tabPayment Ledger Entry` WHERE against_voucher_type=%s "
        "AND against_voucher_no=%s ORDER BY name FOR UPDATE",(original.doctype,original.name),as_dict=True)
    _require({r.name for r in allocated}=={r.name for r in old+rows}
             and amount==-total and _integer(original.outstanding_amount,100)==0,
             "Correction Payment Ledger outstanding reconciliation failed.")


def _submit(note,request):
    note.flags["_ccpc_correction_post_token"]=_CORRECTION_POST_TOKEN
    note.flags["_ccpc_correction_post_request"]=request.name
    note.flags.ignore_permissions=True
    try:
        note.submit()
    finally:
        note.flags.pop("_ccpc_correction_post_token",None)
        note.flags.pop("_ccpc_correction_post_request",None)


def submit_correction_pair(name):
    """Submit both notes or roll back all financial effects; caller owns commit."""
    request,context=_approved_request(name,posting=True)
    pairs=frappe.conf.get("ccpc_intercompany_correction_post_review_pairs")
    if type(pairs) is not list or [context["issuing_company"],context["requesting_company"]] not in pairs:
        frappe.throw("Correction posting review is disabled for this Company pair.",frappe.PermissionError)
    _require(not request.posted_by and not request.posted_at,"Correction already has posting evidence.")
    total=context["original_amount_cents"]
    originals=[frappe.get_doc(dt,context[field],for_update=True) for dt,field in
               (("Sales Invoice","sales_invoice"),("Purchase Invoice","purchase_invoice"))]
    notes=[frappe.get_doc(dt,request.get(field),for_update=True) for dt,field in
           (("Sales Invoice","credit_note"),("Purchase Invoice","debit_note"))]
    day=getdate(notes[0].posting_date)
    _require(getdate(notes[1].posting_date)==day
             and max(getdate(o.posting_date) for o in originals)<=day<=getdate(nowdate()),
             "Correction posting date mismatch.")
    evidence=[]
    for original,note in zip(originals,notes):
        _check_note(note,original,total,day)
        evidence.append((_rows("GL Entry",original),_rows("Payment Ledger Entry",original)))
    savepoint="ccpc_correction_post_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        for note in notes:
            _submit(note,request)
        for original,note,(prior_gl,prior_ple) in zip(originals,notes,evidence):
            original.reload()
            note.reload()
            _check_note(note,original,total,day,submitted=True)
            _require(original.docstatus==1 and _rows("GL Entry",original)==prior_gl,
                     "Original invoice GL evidence changed.")
            expected={key:[value[1],value[0]] for key,value in _gl_totals(prior_gl,original).items()}
            actual=_gl_totals(_rows("GL Entry",note),note,reversal=True,original=original)
            _require(actual==expected,"Correction GL does not exactly reverse original accounts and dimensions.")
            _verify_payment(original,note,total,prior_ple)
        frappe.db.set_value(REQUEST,name,dict(status="Posted",posted_by=frappe.session.user,posted_at=now_datetime()))
        frappe.clear_document_cache(REQUEST,name)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(REQUEST,name)
        raise
    return dict(credit_note=request.credit_note,debit_note=request.debit_note)
