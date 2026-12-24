"""Hold native ledger rebuilds of managed intercompany evidence for separate review.

Accounting repost preconditions run both when saving and at worker start.
Payment-ledger document guard prevents new protected jobs; existing queued
payment-ledger jobs must be checked separately before deployment.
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
