"""Internal return preparation: named authority and historical Finance proof.

No whitelisted endpoint, no posting, no commit.
Caller must hold one transaction through posting and reconcile prior return
history when using allow_history.
"""
import frappe

from ccpcerp.ccpc_erp.bc_issue_runtime import (
    _assert_approval_provenance, _effective_mapping_end, _lock_revisions,
    _lock_scope, _utc,
)
from ccpcerp.ccpc_erp.bc_mapping_policy import MappingPolicyError, is_effective_after_approval
from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError, allocate_return
from ccpcerp.ccpc_erp.linked_return_source import read_original_issue


def _deny_unless(condition, message):
    if not condition:
        frappe.throw(message, frappe.PermissionError)


def _require(condition, message):
    if not condition:
        raise ReturnPolicyError(message)


def _require_named_actor():
    user = frappe.session.user
    _deny_unless(bool(user) and user not in ("Guest", "Administrator"),
                 "A named Stockroom return actor is required.")
    return user


def _assert_return_authority(source, user):
    _deny_unless(user == _require_named_actor(), "Return actor must match the session.")
    users = frappe.db.sql(
        "SELECT enabled FROM `tabUser` WHERE name=%s FOR UPDATE", (user,), as_dict=True)
    _deny_unless(len(users) == 1 and users[0].enabled == 1, "Return actor must be enabled.")
    roles = frappe.db.sql(
        "SELECT role FROM `tabHas Role` WHERE parenttype='User' AND parent=%s "
        "AND role='Stockroom Personnel' FOR UPDATE", (user,), as_dict=True)
    _deny_unless(bool(roles), "An explicitly assigned Stockroom role is required.")
    grants = frappe.db.sql(
        "SELECT name FROM `tabUser Permission` WHERE user=%s AND allow='Company' "
        "AND for_value=%s AND apply_to_all_doctypes=1 "
        "AND IFNULL(applicable_for,'')='' FOR UPDATE",
        (user, source.company), as_dict=True)
    _deny_unless(bool(grants), "Explicit Company permission is required for returns.")
    slips = frappe.db.sql(
        "SELECT owner,approving_supervisor FROM `tabWithdrawal Slip` WHERE name=%s FOR UPDATE",
        (source.slip,), as_dict=True)
    _deny_unless(len(slips) == 1 and slips[0].owner and
                 slips[0].owner == slips[0].approving_supervisor and
                 user != slips[0].owner, "Return actor must differ from the original preparer.")
    frappe.get_doc("Withdrawal Slip", source.slip).check_permission("read")


def _verify_historical_finance(source):
    """Verify original revision identity, one-use signature and event-time validity."""
    companies = frappe.db.sql(
        "SELECT name FROM `tabCompany` WHERE name=%s FOR UPDATE",
        (source.company,), as_dict=True)
    _require(len(companies) == 1, "Original Company missing.")
    dates = frappe.db.sql(
        "SELECT posting_date,posting_time,set_posting_time FROM `tabStock Entry` "
        "WHERE name=%s AND docstatus=1 FOR UPDATE", (source.voucher,), as_dict=True)
    _require(len(dates) == 1 and dates[0].set_posting_time == 1 and
             dates[0].posting_date and dates[0].posting_time is not None,
             "Original posting instant missing.")
    posting = _utc(str(dates[0].posting_date) + " " + str(dates[0].posting_time))
    for kind, scope_field, scope_value, revision_name, value_field, value in (
        ("Expense", "item_group", source.item_group, source.expense_revision,
         "expense_account", source.expense_account),
        ("Center", "beneficiary_department", source.department, source.center_revision,
         "cost_center", source.cost_center),
    ):
        try:
            scope = _lock_scope("CCPC " + kind + " Mapping Scope", source.company,
                                scope_field, scope_value, department_only=(kind == "Center"))
            revisions = _lock_revisions("CCPC " + kind + " Mapping Revision", scope)
            matches = [row for row in revisions if row.name == revision_name]
            _require(len(matches) == 1, "Original mapping revision not found in its scope.")
            row = matches[0]
            _require(row.mapping_scope == scope and row[value_field] == value and
                     row.approval_state == "Approved",
                     "Original approved financial mapping mismatch.")
            _require(row.approval_reference != "CIRCLECI-SYNTHETIC-APPROVAL-NOT-FINANCE-AUTHORIZATION",
                     "Synthetic approval bypass is forbidden for return preparation.")
            _assert_approval_provenance(row, source.company)
            end = _effective_mapping_end(kind, source.company, scope, row)
            _require(is_effective_after_approval(_utc(row.effective_from), end,
                                                _utc(row.approved_at), posting),
                     "Original mapping was not effective at the original issue instant.")
        except MappingPolicyError as exc:
            raise ReturnPolicyError(str(exc)) from exc


def prepare_return_source(slip_name, voucher, row_name, *, allow_history=False):
    user = _require_named_actor()
    source = read_original_issue(slip_name, voucher, row_name, allow_history=allow_history)
    _assert_return_authority(source, user)
    _verify_historical_finance(source)
    return source


def prepare_first_return(slip_name, voucher, row_name, requested_qty):
    source = prepare_return_source(slip_name, voucher, row_name)
    allocation = allocate_return(issued_qty=source.quantity, issue_cost_cents=source.cost_cents,
                                 returned_qty=0, returned_cost_cents=0,
                                 requested_qty=requested_qty)
    return source, allocation
