"""Operational master, independent of depreciation and valuation.

Initial candidate is not exposed to generic user CRUD. A separately reviewed
named-user admission service will own creation and subsequent revisions.
"""
import frappe
from frappe.model.document import Document
from ccpcerp.ccpc_erp import operational_asset_state as state

TOKEN = object()


class CCPCOperationalAsset(Document):
    def validate(self):
        if self.flags.get("_ccpc_operational_asset_token") is not TOKEN:
            frappe.throw("Operational Asset changes require the authorized service.", frappe.PermissionError)
        try:
            values = state.identity({k: self.get(k) for k in state.REQUIRED | state.OPTIONAL})
            before = self.get_doc_before_save()
            if before and any((before.get(k) or None) != values[k] for k in state.IDENTITY_FIELDS):
                raise ValueError("Operational Asset identity changes require a reviewed procedure")
            if self.name and not self.is_new() and self.name != values["asset_id"]:
                raise ValueError("Operational Asset identity drift")
            if not frappe.db.exists("Company", values["company"]):
                raise ValueError("Company does not exist")
            reference = None
            if values["native_asset"]:
                reference = frappe.db.get_value("Asset", values["native_asset"],
                    ["name", "company", "docstatus", "status"], as_dict=True, for_update=True)
            state.check_native_reference(values, reference)
        except ValueError as exc:
            frappe.throw(str(exc), frappe.ValidationError)
        self.update(values)

    def on_trash(self):
        frappe.throw("Operational Asset identities cannot be deleted.", frappe.PermissionError)

    def before_rename(self, old, new, merge=False):
        frappe.throw("Operational Asset identities cannot be renamed.", frappe.PermissionError)
