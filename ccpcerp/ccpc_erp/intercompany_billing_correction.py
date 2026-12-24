"""Read-only eligibility for a full billing-only reversal of an unpaid pair.

This is a correction preflight, not permission to post a credit/debit note.
Physical material returns, partial credits, settled invoices and rebilling
require separate policies. No internal commit or public API.
"""
import frappe

from ccpcerp.ccpc_erp.intercompany_invoice_drafts import (
    _approved, _defaults, _party, _recharge_item, _check_invoice,
)
from ccpcerp.ccpc_erp.intercompany_invoice_posting import _check_links, _ledger
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _unadjusted(invoice,total,expected_draft=None):
    """Refuse even cancelled/delinked adjustment history in initial scope."""
    _require(_integer(invoice.outstanding_amount,100)==total,
             "Correction requires a completely unpaid invoice.")
    other=frappe.db.sql(
        "SELECT name,docstatus FROM "+chr(96)+"tab"+invoice.doctype+chr(96)+
        " WHERE return_against=%s ORDER BY name FOR UPDATE",
        (invoice.name,),as_dict=True)
    _require((not other if expected_draft is None else
              len(other)==1 and other[0].name==expected_draft and other[0].docstatus==0),
             "Prior credit or debit note history requires separate review.")
    allocations=frappe.db.sql(
        "SELECT name FROM `tabPayment Ledger Entry` WHERE against_voucher_type=%s "
        "AND against_voucher_no=%s AND (voucher_type!=%s OR voucher_no!=%s) "
        "ORDER BY name FOR UPDATE",
        (invoice.doctype,invoice.name,invoice.doctype,invoice.name),as_dict=True)
    _require(not allocations,"Prior payment or adjustment history requires separate review.")
    cancelled=frappe.db.sql(
        "SELECT name FROM `tabGL Entry` WHERE voucher_type=%s AND voucher_no=%s "
        "AND is_cancelled=1 ORDER BY name FOR UPDATE",
        (invoice.doctype,invoice.name),as_dict=True)
    _require(not cancelled,"Prior cancelled ledger evidence requires separate review.")


def read_billing_correction_context(name):
    return _read_billing_correction_context(name)


def _read_billing_correction_context(name, *, draft_pair=None):
    """Return exact original unpaid pair evidence to the original checker.

    All locks are caller-owned. A future correction service must re-run this
    preflight in the same transaction as durable request/approval/posting.
    """
    batch,total=_approved(name,existing_pair=True,correction=True)
    pairs=frappe.conf.get("ccpc_intercompany_correction_review_pairs")
    if type(pairs) is not list or [batch.issuing_company,batch.requesting_company] not in pairs:
        frappe.throw("Billing correction review is disabled for this Company pair.",frappe.PermissionError)
    code=_recharge_item(batch)
    issuer=_defaults(batch,batch.issuing_company)
    buyer=_defaults(batch,batch.requesting_company)
    customer=_party(batch,"Customer",batch.requesting_company,batch.issuing_company,issuer.receivable_account)
    supplier=_party(batch,"Supplier",batch.issuing_company,batch.requesting_company,buyer.payable_account)
    sales=frappe.get_doc("Sales Invoice",batch.sales_invoice,for_update=True)
    purchase=frappe.get_doc("Purchase Invoice",batch.purchase_invoice,for_update=True)
    _check_links(batch,sales,purchase)
    for invoice,defaults,party in ((sales,issuer,customer),(purchase,buyer,supplier)):
        _check_invoice(batch,invoice,defaults,total,party,code,submitted=True)
        _unadjusted(invoice,total, draft_pair.get(invoice.doctype) if draft_pair else None)
        _ledger(invoice,defaults,total,party)
    return dict(batch=batch.name,sales_invoice=sales.name,purchase_invoice=purchase.name,
                issuing_company=batch.issuing_company,requesting_company=batch.requesting_company,
                original_amount_cents=total,maximum_full_credit_cents=total,
                approval_digest=batch.review_approval_digest,scope="unpaid_full_billing_only")
