"""Reserved immutable evidence for an eventual atomic linked return service.

No record creation is enabled yet. Do not loosen this gate independently of
the reviewed posting transaction and ledger reconciliation.
"""
import frappe
from frappe.model.document import Document


class CCPCMaterialReturn(Document):
    def validate(self):
        frappe.throw("Material return records are disabled until controlled posting is implemented.")

    def before_rename(self, old, new, merge=False):
        frappe.throw("Material return history cannot be renamed.")

    def on_trash(self):
        frappe.throw("Material return history cannot be deleted.")
