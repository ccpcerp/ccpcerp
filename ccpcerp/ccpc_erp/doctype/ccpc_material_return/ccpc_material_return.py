"""Immutable evidence written only by the internal reviewed posting service."""
import frappe
from frappe.model.document import Document


class CCPCMaterialReturn(Document):
    def validate(self):
        if not self.is_new() or getattr(frappe.flags,"ccpc_return_record_writer",None) is not self:
            frappe.throw("Material return records are disabled until controlled posting is implemented.")

    def before_rename(self, old, new, merge=False):
        frappe.throw("Material return history cannot be renamed.")

    def on_trash(self):
        frappe.throw("Material return history cannot be deleted.")
