"""Create only the aircon desk role before metadata sync; grant no user access."""
import frappe


def ensure_aircon_role():
    role = "Aircon Maintenance Personnel"
    if not frappe.db.exists("Role", role):
        frappe.get_doc(dict(doctype="Role", role_name=role, desk_access=1,
                            is_custom=1)).insert(ignore_permissions=True)
