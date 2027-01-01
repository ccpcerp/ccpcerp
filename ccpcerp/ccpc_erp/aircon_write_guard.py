"""Separate internal write capability for aircon cleaning records."""
import frappe

TOKEN = object()


def require_service(doc):
    if doc.flags.get("_ccpc_aircon_write_token") is not TOKEN:
        frappe.throw("Aircon records require the authorized service.", frappe.PermissionError)
