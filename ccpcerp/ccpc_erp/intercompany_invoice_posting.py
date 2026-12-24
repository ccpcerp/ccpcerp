"""Internal atomic native invoice submission for the bounded recharge review.

No public endpoint; explicit separate posting scope, zero-tax synthetic review
only. The caller owns commit/rollback. Ordinary invoice mutation stays blocked.
"""
from uuid import uuid4

import frappe

from ccpcerp.ccpc_erp.intercompany_invoice_drafts import (
    _approved, _defaults, _party, _recharge_item, _check_invoice, _POST_PAIR_TOKEN,
)
from ccpcerp.ccpc_erp.intercompany_batch_prepare import BATCH
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _check_links(batch,sales,purchase):
    _require(sales.name==batch.sales_invoice and purchase.name==batch.purchase_invoice
             and sales.inter_company_invoice_reference==purchase.name
             and purchase.inter_company_invoice_reference==sales.name,
             "Invoice reciprocal link mismatch.")


def _ledger(invoice,defaults,total,party):
    sales=invoice.doctype=="Sales Invoice"
    entries=frappe.db.sql(
        "SELECT company,account,debit,credit,party_type,party,department,cost_center,"
        "account_currency,debit_in_account_currency,credit_in_account_currency "
        "FROM `tabGL Entry` WHERE voucher_type=%s AND voucher_no=%s AND is_cancelled=0 "
        "ORDER BY name FOR UPDATE",(invoice.doctype,invoice.name),as_dict=True)
    party_account=defaults.receivable_account if sales else defaults.payable_account
    offset=defaults.income_account if sales else defaults.expense_account
    _require(party_account!=offset and bool(entries),"Invoice ledger accounts missing.")
    balances={party_account:[0,0],offset:[0,0]}
    departments={}
    for row in entries:
        _require(row.company==invoice.company and row.account in balances
                 and row.account_currency=="PHP","Unexpected invoice ledger account or Company.")
        debit,credit=_integer(row.debit,100),_integer(row.credit,100)
        _require(debit>=0 and credit>=0 and bool(debit)!=bool(credit)
                 and debit==_integer(row.debit_in_account_currency,100)
                 and credit==_integer(row.credit_in_account_currency,100),
                 "Invoice ledger currency or sign mismatch.")
        balances[row.account][0]+=debit
        balances[row.account][1]+=credit
        if row.account==party_account:
            _require(row.party_type==("Customer" if sales else "Supplier") and row.party==party,
                     "Invoice ledger party mismatch.")
        else:
            _require(not row.party and row.cost_center==defaults.cost_center,
                     "Invoice ledger offset attribution mismatch.")
            if not sales:
                departments[row.department]=departments.get(row.department,0)+debit-credit
    _require(balances[party_account]==([total,0] if sales else [0,total])
             and balances[offset]==([0,total] if sales else [total,0]),
             "Invoice ledger debit or credit reconciliation failed.")
    if not sales:
        expected={}
        for item in invoice.items:
            expected[item.department]=expected.get(item.department,0)+_integer(item.net_amount,100)
        _require(departments==expected,"Purchase ledger Department reconciliation failed.")
    stock=frappe.db.sql("SELECT name FROM `tabStock Ledger Entry` WHERE voucher_type=%s "
                        "AND voucher_no=%s FOR UPDATE",(invoice.doctype,invoice.name))
    _require(not stock,"Recharge invoice unexpectedly posted stock.")

    # ERPNext records both receivables and payables as positive outstanding
    # amounts in Payment Ledger (unlike the signed GL net balance).
    payments=frappe.db.sql(
        "SELECT company,account_type,account,party_type,party,voucher_type,voucher_no,"
        "against_voucher_type,against_voucher_no,amount,amount_in_account_currency,"
        "account_currency,delinked,docstatus FROM `tabPayment Ledger Entry` "
        "WHERE voucher_type=%s AND voucher_no=%s ORDER BY name FOR UPDATE",
        (invoice.doctype,invoice.name),as_dict=True)
    _require(bool(payments),"Invoice Payment Ledger missing.")
    outstanding=0
    for row in payments:
        amount=_integer(row.amount,100)
        _require(row.company==invoice.company and row.account==party_account
                 and row.account_type==("Receivable" if sales else "Payable")
                 and row.party_type==("Customer" if sales else "Supplier") and row.party==party
                 and row.voucher_type==row.against_voucher_type==invoice.doctype
                 and row.voucher_no==row.against_voucher_no==invoice.name
                 and row.account_currency=="PHP" and not row.delinked and row.docstatus==1
                 and amount>0 and amount==_integer(row.amount_in_account_currency,100),
                 "Invoice Payment Ledger identity or amount mismatch.")
        outstanding+=amount
    _require(outstanding==total and _integer(invoice.outstanding_amount,100)==total,
             "Invoice Payment Ledger outstanding reconciliation failed.")


def _native_submit(doc,batch):
    doc.flags["_ccpc_pair_submit_token"]=_POST_PAIR_TOKEN
    doc.flags["_ccpc_pair_submit_batch"]=batch.name
    doc.flags.ignore_permissions=True
    try:
        doc.submit()
    finally:
        doc.flags.pop("_ccpc_pair_submit_token",None)
        doc.flags.pop("_ccpc_pair_submit_batch",None)


def submit_paired_invoices(name):
    """Submit the persisted pair, reconcile actual GL, then mark Invoiced."""
    batch,total=_approved(name,existing_pair=True)
    pairs=frappe.conf.get("ccpc_intercompany_invoice_post_review_pairs")
    if type(pairs) is not list or [batch.issuing_company,batch.requesting_company] not in pairs:
        frappe.throw("Paired invoice posting review is disabled for this Company pair.",frappe.PermissionError)
    code=_recharge_item(batch)
    issuer=_defaults(batch,batch.issuing_company)
    buyer=_defaults(batch,batch.requesting_company)
    customer=_party(batch,"Customer",batch.requesting_company,batch.issuing_company,issuer.receivable_account)
    supplier=_party(batch,"Supplier",batch.issuing_company,batch.requesting_company,buyer.payable_account)
    sales=frappe.get_doc("Sales Invoice",batch.sales_invoice,for_update=True)
    purchase=frappe.get_doc("Purchase Invoice",batch.purchase_invoice,for_update=True)
    _check_links(batch,sales,purchase)
    for invoice,defaults,party in ((sales,issuer,customer),(purchase,buyer,supplier)):
        _check_invoice(batch,invoice,defaults,total,party,code)
        _require(not frappe.db.sql("SELECT name FROM `tabGL Entry` WHERE voucher_type=%s "
                 "AND voucher_no=%s FOR UPDATE",(invoice.doctype,invoice.name)),
                 "Draft invoice already has ledger evidence.")
        _require(not frappe.db.sql("SELECT name FROM `tabPayment Ledger Entry` WHERE voucher_type=%s "
                 "AND voucher_no=%s FOR UPDATE",(invoice.doctype,invoice.name)),
                 "Draft invoice already has Payment Ledger evidence.")
    savepoint="ccpc_post_pair_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        _native_submit(sales,batch)
        # Native reciprocal linking updates the other draft's modified time.
        purchase=frappe.get_doc("Purchase Invoice",batch.purchase_invoice,for_update=True)
        _check_invoice(batch,purchase,buyer,total,supplier,code)
        _native_submit(purchase,batch)
        sales=frappe.get_doc("Sales Invoice",batch.sales_invoice,for_update=True)
        purchase=frappe.get_doc("Purchase Invoice",batch.purchase_invoice,for_update=True)
        _check_links(batch,sales,purchase)
        for invoice,defaults,party in ((sales,issuer,customer),(purchase,buyer,supplier)):
            _check_invoice(batch,invoice,defaults,total,party,code,submitted=True)
            _ledger(invoice,defaults,total,party)
        frappe.db.set_value(BATCH,name,dict(status="Invoiced"))
        frappe.clear_document_cache(BATCH,name)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(BATCH,name)
        raise
    return dict(sales_invoice=sales.name,purchase_invoice=purchase.name)
