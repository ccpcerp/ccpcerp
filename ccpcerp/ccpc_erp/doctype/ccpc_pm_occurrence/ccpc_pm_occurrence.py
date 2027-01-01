"""Protected PM record; normal Desk/API writes are not authorized."""
import frappe
from frappe.model.document import Document

from ccpcerp.ccpc_erp.pm_write_guard import forbid_delete, require_service


class CCPCPMOccurrence(Document):
    def before_insert(self):
        require_service(self, frappe)

    def validate(self):
        require_service(self, frappe)
        if not self.is_new():
            frappe.throw("Completed PM history is immutable.", frappe.PermissionError)

    def on_trash(self):
        forbid_delete(frappe)

    def before_rename(self, old, new, merge=False):
        frappe.throw("Maintenance record identities cannot be renamed.", frappe.PermissionError)
