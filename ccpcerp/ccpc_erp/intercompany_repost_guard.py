"""Hold native ledger rebuilds of managed intercompany evidence for separate review.

Accounting repost preconditions run both when saving and at worker start.
Payment-ledger requests are checked at save, worker dispatch and direct HTTP
entry. Already running jobs must be drained before deployment.
"""
import frappe
from ccpcerp.ccpc_erp.intercompany_payment_guard import _protected_links


def _guard_vouchers(vouchers):
    for dt,name in sorted(set((row.voucher_type,row.voucher_no) for row in vouchers
                              if row.voucher_type and row.voucher_no)):
        if dt in ("Sales Invoice","Purchase Invoice"):
            if any(_protected_links(dt,name)):
                _deny()
        elif dt in ("Payment Entry","Journal Entry"):
            # Check persisted references AND ledger history, including delinked
            # rows: cancellation or a removed reference cannot hide evidence.
            table,kind,ref=("Payment Entry Reference","reference_doctype","reference_name") if dt=="Payment Entry" else (
                "Journal Entry Account","reference_type","reference_name")
            references=frappe.db.sql("SELECT "+kind+","+ref+" FROM "+chr(96)+"tab"+table+chr(96)+
                " WHERE parent=%s AND parenttype=%s",(name,dt))
            references+=frappe.db.sql("SELECT against_voucher_type,against_voucher_no FROM `tabPayment Ledger Entry`"
                " WHERE voucher_type=%s AND voucher_no=%s",(dt,name))
            for ref_dt,ref_name in references:
                if any(_protected_links(ref_dt,ref_name)):
                    _deny()


def _deny():
    frappe.throw("Ledger repost of protected intercompany billing evidence requires separate review.",
                 frappe.ValidationError)


def protect_payment_ledger_repost(doc,method=None):
    _guard_vouchers(doc.get("repost_vouchers",[]))


class RepostAccountingLedgerMixin:
    def validate_repost_preconditions(self):
        _guard_vouchers(self.get("vouchers",[]))
        return super().validate_repost_preconditions()


_PAYMENT_REPOST_METHOD = (
    "erpnext.accounts.doctype.repost_payment_ledger.repost_payment_ledger.start_payment_ledger_repost"
)


def _check_payment_repost_job(docname):
    if not isinstance(docname,str) or not docname:
        frappe.throw("A native payment ledger repost document is required.",frappe.ValidationError)
    doc=frappe.get_doc("Repost Payment Ledger",docname)
    doc.check_permission("submit")
    protect_payment_ledger_repost(doc)


def protect_repost_background_job(method=None,kwargs=None,**unused):
    """Frappe dispatch hook also covers previously queued native method names.

    No writes or commits here: rejected legacy job fails before native execution;
    its persisted Queued/Failed status requires explicit operator review.
    """
    if method==_PAYMENT_REPOST_METHOD:
        _check_payment_repost_job((kwargs or {}).get("docname"))


@frappe.whitelist()
def start_payment_ledger_repost(docname=None):
    """Protect direct whitelisted dispatch while retaining native permission checks."""
    _check_payment_repost_job(docname)
    from erpnext.accounts.doctype.repost_payment_ledger.repost_payment_ledger import (
        start_payment_ledger_repost as native_start,
    )
    return native_start(docname=docname)
