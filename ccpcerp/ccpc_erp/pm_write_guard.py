"""Internal PM document write capability; never exposed to clients."""
TOKEN = object()


def require_service(doc, frappe):
    if doc.flags.get("_ccpc_pm_write_token") is not TOKEN:
        frappe.throw("PM documents require the authorized service.", frappe.PermissionError)


def forbid_delete(frappe):
    frappe.throw("PM documents cannot be deleted.", frappe.PermissionError)
