"""Define the PM Page role before metadata sync; assign no permissions/users."""
import frappe


def ensure_lubrication_role():
    role = "Lubrication Personnel"
    if not frappe.db.exists("Role", role):
        frappe.get_doc(dict(doctype="Role", role_name=role, desk_access=1,
                            is_custom=1)).insert(ignore_permissions=True)
