"""Protected aircon records; no generic write authority."""
import frappe
from frappe.model.document import Document
from ccpcerp.ccpc_erp.aircon_write_guard import require_service


class CCPCAirconOccurrence(Document):
    def before_insert(self):
        require_service(self)

    def validate(self):
        require_service(self)
        if not self.is_new():
            frappe.throw("Completed aircon history is immutable.", frappe.PermissionError)

    def on_trash(self):
        frappe.throw("Aircon maintenance records cannot be deleted.", frappe.PermissionError)

    def before_rename(self, old, new, merge=False):
        frappe.throw("Aircon maintenance identities cannot be renamed.", frappe.PermissionError)
