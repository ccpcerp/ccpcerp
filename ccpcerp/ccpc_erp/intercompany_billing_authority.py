# Copyright (c) 2026, CCPC and contributors
"""Fail-closed named-user authority for intercompany material billing.

Role definitions grant no named users access; each Company User Permission
must be assigned separately by an authorized administrator in the target site.
No Administrator/System Manager break-glass bypass exists in normal methods.
"""
import frappe
from frappe import _


PREPARER_ROLE = "CCPC Billing Preparer"
CHECKER_ROLE = "Finance Controller"


def require_named_billing_role(role):
    """Require a named enabled user and explicit billing role."""
    actor = frappe.session.user
    if (
        not isinstance(actor, str)
        or not actor.strip()
        or actor.casefold() in {"guest", "administrator"}
    ):
        frappe.throw(_("A named billing actor is required."), exc=frappe.PermissionError)

    users = frappe.db.sql(
        "SELECT enabled FROM `tabUser` WHERE name=%s FOR UPDATE",
        (actor,), as_dict=True,
    )
    if len(users) != 1 or users[0].enabled != 1:
        frappe.throw(_("Billing actor is not an enabled User."), exc=frappe.PermissionError)

    if role not in (PREPARER_ROLE, CHECKER_ROLE):
        frappe.throw(_("Unknown billing authority role."), exc=frappe.PermissionError)

    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parentfield='roles' "
        "AND parent=%s ORDER BY role,name FOR UPDATE", (actor,), as_dict=True,
    )
    assigned = {row.role for row in roles}
    if role not in assigned:
        frappe.throw(
            _("Billing actor lacks the required explicit role."),
            exc=frappe.PermissionError,
        )

    if "Stockroom Personnel" in assigned:
        frappe.throw(
            _("Stockroom Personnel cannot authorize intercompany billing."),
            exc=frappe.PermissionError,
        )

    return actor


def require_billing_actor(role, issuing_company, requesting_company):
    """Require a named enabled user, explicit role and BOTH Company grants."""
    actor = require_named_billing_role(role)
    if (any(not isinstance(c, str) or not c or c != c.strip()
            for c in (issuing_company, requesting_company))
            or issuing_company == requesting_company):
        frappe.throw(_("Two distinct billing Companies are required."))

    # Both grants are read in a deterministic order and locked until the
    # caller completes its transaction. This is authority only, not posting.
    for company in sorted((issuing_company, requesting_company)):
        # Match the existing Finance mapping workflow's strict Company grant:
        # a generic User Permission for Company applying to all DocTypes.
        grants = frappe.db.sql(
            """SELECT name FROM `tabUser Permission`
            WHERE user=%s AND allow='Company' AND for_value=%s
              AND apply_to_all_doctypes=1 AND IFNULL(applicable_for, '')=''
            ORDER BY name FOR UPDATE""",
            (actor, company),
            as_dict=True,
        )
        if not grants:
            frappe.throw(
                _("Billing actor lacks explicit permissions for a required Company."),
                exc=frappe.PermissionError,
            )
    return actor


def require_distinct_billing_review(maker, checker):
    if (
        not isinstance(maker, str) or not maker.strip()
        or not isinstance(checker, str) or not checker.strip()
        or maker.casefold() == checker.casefold()
        or maker.casefold() in {"administrator", "guest"}
        or checker.casefold() in {"administrator", "guest"}
    ):
        frappe.throw(
            _("Billing preparation and Finance approval require two different named users."),
            exc=frappe.PermissionError,
        )
    return maker, checker
