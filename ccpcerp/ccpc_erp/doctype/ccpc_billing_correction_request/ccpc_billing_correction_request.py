"""Correction evidence can only be inserted by the internal request service."""
import frappe
from frappe.model.document import Document


class CCPCBillingCorrectionRequest(Document):
    def validate(self):
        from ccpcerp.ccpc_erp.intercompany_correction_request import _REQUEST_TOKEN
        if not self.is_new() or self.flags.get("_ccpc_correction_request_token") is not _REQUEST_TOKEN:
            frappe.throw("Billing correction evidence is controlled by the correction service.", frappe.PermissionError)

    def before_rename(self, old, new, merge=False):
        frappe.throw("Billing correction history cannot be renamed.", frappe.PermissionError)

    def on_trash(self):
        frappe.throw("Billing correction history cannot be deleted.", frappe.PermissionError)

    def before_discard(self):
        frappe.throw("Billing correction history cannot be discarded.", frappe.PermissionError)
