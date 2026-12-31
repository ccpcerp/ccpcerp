"""Schema-only stage: writes remain disabled until reviewed service integration."""
import frappe
from frappe.model.document import Document


class CCPCPMOccurrence(Document):
    def before_insert(self):
        self._hold()

    def validate(self):
        self._hold()

    def on_trash(self):
        self._hold()

    def _hold(self):
        frappe.throw("PM write service is not enabled.", frappe.PermissionError)
