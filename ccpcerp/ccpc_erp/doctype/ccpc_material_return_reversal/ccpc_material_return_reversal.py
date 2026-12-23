"""Immutable reversal evidence written only by the internal reversal service."""
import frappe
from frappe.model.document import Document


class CCPCMaterialReturnReversal(Document):
    def validate(self):
        if not self.is_new() or getattr(frappe.flags, "ccpc_return_reversal_writer", None) is not self:
            frappe.throw("Material return reversal evidence is controlled by the reversal service.")

    def before_rename(self, old, new, merge=False):
        frappe.throw("Material return reversal history cannot be renamed.")

    def on_trash(self):
        frappe.throw("Material return reversal history cannot be deleted.")
