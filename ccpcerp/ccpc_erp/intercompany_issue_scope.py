"""Restricted cross-company issue review scope; billing remains disabled.

This is an opt-in development candidate, not an approved accounting release.
The original issuer's signed expense/center mapping still owns the issue GL.
No requesting-Company financial entry is created by this module.
"""
import frappe
from frappe import _

from ccpcerp.ccpc_erp.phase1_release_scope import require_same_company_issue, Phase1ScopeError


def require_issue_scope(slip):
    issuing = slip.company
    requesting = slip.requesting_company
    if issuing == requesting:
        try:
            return require_same_company_issue(issuing, requesting)
        except Phase1ScopeError as exc:
            frappe.throw(_(str(exc)), frappe.PermissionError)

    def need(condition, message):
        if not condition:
            frappe.throw(_(message), frappe.PermissionError)

    need(all(isinstance(c, str) and c and c == c.strip() for c in (issuing, requesting)),
         "Exact issuing and requesting Companies are required.")
    # Exact pair allowlist; no implicit enablement by truthy strings or wildcards.
    pairs = frappe.conf.get("ccpc_intercompany_issue_review_pairs")
    need(type(pairs) is list and [issuing, requesting] in pairs,
         "Cross-company issue review is disabled for this Company pair.")
    # First review excludes Equipment and Job Order ambiguity across legal entities.
    need(not slip.get("equipment") and not slip.get("job_order"),
         "Cross-company equipment and Job Order attribution require separate review.")
    need(bool(slip.get("work_for_department")) and bool(slip.get("department")),
         "Explicit issuing and requesting Departments are required.")
    actor = frappe.session.user
    need(isinstance(actor, str) and actor and actor.casefold() not in ("guest", "administrator"),
         "A named Stockroom employee is required.")
    users = frappe.db.sql("SELECT enabled FROM `tabUser` WHERE name=%s FOR UPDATE",
                          (actor,), as_dict=True)
    need(len(users) == 1 and users[0].enabled == 1, "Enabled Stockroom employee required.")
    roles = frappe.db.sql("SELECT role FROM `tabHas Role` WHERE parent=%s "
                          "AND parenttype='User' AND parentfield='roles' ORDER BY role,name FOR UPDATE",
                          (actor,), as_dict=True)
    need(any(r.role == "Stockroom Personnel" for r in roles), "Explicit Stockroom role required.")
    for company in sorted((issuing, requesting)):
        masters = frappe.db.sql("SELECT name,default_currency FROM `tabCompany` WHERE name=%s FOR UPDATE",
                                (company,), as_dict=True)
        need(len(masters) == 1 and masters[0].name == company and masters[0].default_currency == "PHP",
             "Cross-company review requires two PHP Companies.")
        grants = frappe.db.sql("SELECT name FROM `tabUser Permission` WHERE user=%s AND allow='Company' "
                               "AND for_value=%s AND apply_to_all_doctypes=1 AND IFNULL(applicable_for,'')='' "
                               "ORDER BY name FOR UPDATE", (actor, company), as_dict=True)
        need(bool(grants), "Explicit Stockroom permission for both Companies required.")
    for company, department in sorted(((issuing, slip.work_for_department), (requesting, slip.department))):
        rows = frappe.db.sql("SELECT name,company,is_group,disabled FROM `tabDepartment` WHERE name=%s FOR UPDATE",
                             (department,), as_dict=True)
        need(len(rows) == 1 and rows[0].name == department and rows[0].company == company
             and not rows[0].is_group and not rows[0].disabled,
             "Cross-company Departments must be enabled leaves in their respective Companies.")
    return issuing


def require_open_issue_month(slip, posting_date):
    """Serialize linked cross-company posting with month approval.

    Called after require_issue_scope has locked both Company rows in
    deterministic order. Repeat the current-read lock here so the helper
    does not depend on an earlier nonlocking snapshot. No internal commit.
    """
    if slip.company == slip.requesting_company:
        return
    from frappe.utils import getdate, get_first_day
    if not posting_date:
        frappe.throw(_("Cross-company issue posting date is required."))
    for company in sorted((slip.company, slip.requesting_company)):
        rows = frappe.db.sql("SELECT name FROM `tabCompany` WHERE name=%s FOR UPDATE",
                             (company,), as_dict=True)
        if len(rows)!=1 or rows[0].name!=company:
            frappe.throw(_("Cross-company issue Company identity could not be verified."))
    month=get_first_day(getdate(posting_date))
    batches=frappe.db.sql(
        "SELECT name,status,approved_by,approved_on,finalized_by,finalized_on,"
        "sales_invoice,purchase_invoice,review_approval_digest "
        "FROM `tabIntercompany Material Billing Batch` "
        "WHERE issuing_company=%s AND requesting_company=%s AND billing_month=%s "
        "ORDER BY name FOR UPDATE",
        (slip.company,slip.requesting_company,month),as_dict=True)
    # Only a clean, unapproved Draft is open to additional source posting.
    # Approval will fail on changed membership until a controlled correction
    # policy exists. Never reopen a cancelled or inconsistent historical batch.
    for batch in batches:
        if batch.status!="Draft" or any(batch.get(field) for field in (
                "approved_by","approved_on","finalized_by","finalized_on",
                "sales_invoice","purchase_invoice","review_approval_digest")):
            frappe.throw(_("Cross-company issue posting is blocked for a finalized or approved billing month."),
                         frappe.ValidationError)
