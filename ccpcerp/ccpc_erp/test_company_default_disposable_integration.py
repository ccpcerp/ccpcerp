# Copyright (c) 2026, CCPC and contributors
"""Synthetic PR46-only Frappe v16/MariaDB integration of Cost Center resolution.

Unlike pure policy tests, this invokes the actual server-side locked SQL
resolver, native Company/Cost Center/Account masters, a genuine independent
signed Expense approval, and actual Center Draft/approval rows.

Only the unrelated Withdrawal Slip source and posting timestamp are stubbed:
NO real voucher is inserted or stock/GL ledger posted by these tests. Source
company constants are patched *in this test process only* so ERPNext's
synthetic _Test Company fixture exercises the CCPC/RMC default code path.
Exact real CCPC/RMC literals are covered by separate seven pure-policy tests.
Never run against persistent DEVELOPMENT or PRODUCTION.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ccpcerp.ccpc_erp import bc_issue_runtime as runtime
from ccpcerp.ccpc_erp import bc_issue_allocation as allocation
from ccpcerp.ccpc_erp.bc_issue_allocation import IssueLine
from ccpcerp.ccpc_erp.bc_mapping_policy import MappingPolicyError
from ccpcerp.ccpc_erp.bc_mapping_workflow import propose_mapping
from ccpcerp.ccpc_erp.ci_company_default_pr46_site_guard import (
    assert_disposable_pr46_site,
)
from ccpcerp.ccpc_erp import test_finance_withdrawal_billing_bridge_disposable as finance

COMPANY = "_Test Company"
GROUP = "_Test Item Group"
ACCOUNT = "Stock Adjustment - _TC"
OTHER_COMPANY = "_Test Company 5"
SOURCE = "PR46 synthetic source row"
ITEM = "PR46-SYNTHETIC-NO-POSTING"


class TestCompanyDefaultDisposableIntegration(ERPNextTestSuite):
    """All writes/locking happen in the wholly disposable GitHub runner site."""

    # Borrow only established real finance maker/checker helper methods.
    _actor = finance.TestFinanceWithdrawalBillingBridgeDisposable._actor
    _approve_signed = finance.TestFinanceWithdrawalBillingBridgeDisposable._approve_signed

    def setUp(self):
        # No ERPNext test fixture, user or SQL touch until this exact guard passes.
        assert_disposable_pr46_site(
            getattr(frappe.local, "site", None),
            db_host=frappe.conf.get("db_host"),
            db_type=frappe.conf.get("db_type", "mariadb"),
        )
        super().setUp()
        self.addCleanup(frappe.set_user, "Administrator")
        frappe.set_user("Administrator")
        self.load_test_records("Stock Entry")
        self.assertTrue(frappe.db.exists("Company", COMPANY))
        self.assertTrue(frappe.db.exists("Item Group", GROUP))
        self.assertTrue(frappe.db.exists("Account", ACCOUNT))
        self.assertEqual(frappe.db.get_value("Account", ACCOUNT, "company"), COMPANY)
        self.assertEqual(frappe.db.get_value("Account", ACCOUNT, "root_type"), "Expense")

        self.center = frappe.db.get_value(
            "Cost Center", {"company": COMPANY, "is_group": 0, "disabled": 0}, "name",
        )
        self.assertTrue(self.center, "Disposable source Company needs an enabled leaf Cost Center")
        # A new beneficiary for every method prevents reuse of mapping scope.
        department = frappe.get_doc({
            "doctype": "Department",
            "department_name": "PR46 Default CI " + frappe.generate_hash(length=12),
            "company": COMPANY,
            "is_group": 0,
        }).insert(ignore_permissions=True)
        self.department = department.name
        self.assertEqual(frappe.db.get_value("Department", self.department, "company"), COMPANY)

        # Real role/grant and signed Expense approval: do NOT fake signatures.
        self._actor(finance.MAKER, "CCPC Mapping Preparer")
        self._actor(finance.CHECKER, "CCPC Accounting Mapping Approver")
        self.expense_revision = self._approve_signed("Expense", GROUP, ACCOUNT)
        frappe.set_user("Administrator")
        self.assertEqual(
            frappe.db.get_value("CCPC Expense Mapping Revision",
                                self.expense_revision, "approval_state"), "Approved",
        )
        self.assertTrue(frappe.db.get_value(
            "CCPC Expense Mapping Revision", self.expense_revision, "approval_reference",
        ))

        # Test-only adaptation of existing ERPNext synthetic masters; no source
        # modification and never a real Company master.
        original = dict(allocation.COMPANY_DEFAULT_COST_CENTERS)
        self.addCleanup(
            lambda: allocation.COMPANY_DEFAULT_COST_CENTERS.clear()
            or allocation.COMPANY_DEFAULT_COST_CENTERS.update(original)
        )
        allocation.COMPANY_DEFAULT_COST_CENTERS.clear()
        allocation.COMPANY_DEFAULT_COST_CENTERS[COMPANY] = self.center
        self.assertIs(runtime.COMPANY_DEFAULT_COST_CENTERS,
                      allocation.COMPANY_DEFAULT_COST_CENTERS)
        frappe.db.set_value("Company", COMPANY, "cost_center", self.center)
        self.assertEqual(frappe.db.get_value("Company", COMPANY, "cost_center"), self.center)
        self.assertEqual(
            frappe.db.count("CCPC Center Mapping Scope", {
                "company": COMPANY, "beneficiary_department": self.department,
            }), 0,
        )
        self.assertTrue(frappe.get_meta("Stock Entry Detail").has_field(
            "ccpc_center_assignment_source"
        ))

    def tearDown(self):
        frappe.set_user("Administrator")
        super().tearDown()

    @contextmanager
    def _source(self, group=GROUP):
        """Stub ONLY unrelated source/procurement, not Company/Center SQL or signing."""
        with (
            patch.object(runtime, "resolve_beneficiary_department",
                         return_value=self.department),
            patch.object(runtime, "_locked_source_lines", return_value=(
                IssueLine(SOURCE, ITEM, group),
            )),
            patch.object(runtime, "require_maintenance_pilot_use", return_value=None),
            patch.object(runtime, "_validated_voucher_posting_utc",
                         side_effect=lambda entry: datetime.now(timezone.utc)),
        ):
            yield

    def _resolve(self, group=GROUP):
        with self._source(group):
            return runtime.resolve_locked_original_issue(
                frappe._dict({"name": "PR46 unsaved synthetic slip", "company": COMPANY,
                              "ccpc_material_use": "Routine Maintenance"}),
                frappe._dict(),
            )

    def test_a_real_signed_expense_and_locked_company_default(self):
        with self._source():
            intent = runtime.resolve_locked_original_issue(
                frappe._dict({"name": "PR46 unsaved synthetic slip", "company": COMPANY,
                              "ccpc_material_use": "Routine Maintenance"}),
                frappe._dict(),
            )
        self.assertEqual(len(intent), 1)
        row = intent[0]
        self.assertEqual(row.company, COMPANY)
        self.assertEqual(row.beneficiary_department, self.department)
        self.assertEqual(row.cost_center, self.center)
        self.assertEqual(row.center_source, "Company Default")
        self.assertIsNone(row.center_revision)
        self.assertEqual(row.expense_revision, self.expense_revision)
        self.assertEqual(row.expense_account, ACCOUNT)
        self.assertEqual(frappe.db.count("Stock Entry", {"company": COMPANY,
                                "withdrawal_slip": "PR46 unsaved synthetic slip"}), 0)

    def test_b_mismatched_company_default_denied_at_locked_company(self):
        frappe.db.set_value("Company", COMPANY, "cost_center", None)
        with self.assertRaisesRegex(
            MappingPolicyError, "Company default Cost Center is not the authorized",
        ):
            self._resolve()

    def test_c_genuinely_signed_department_revision_takes_precedence(self):
        center_revision = self._approve_signed("Center", self.department, self.center)
        frappe.set_user("Administrator")
        self.assertEqual(frappe.db.get_value(
            "CCPC Center Mapping Revision", center_revision, "approval_state",
        ), "Approved")
        row, = self._resolve()
        self.assertEqual(row.cost_center, self.center)
        self.assertEqual(row.center_revision, center_revision)
        self.assertEqual(row.center_source, "Signed Department Revision")
        self.assertEqual(row.expense_revision, self.expense_revision)

    def test_d_draft_department_scope_blocks_company_fallback(self):
        frappe.set_user(finance.MAKER)
        draft = propose_mapping("Center", COMPANY, self.department, self.center)
        frappe.set_user("Administrator")
        self.assertEqual(draft["state"], "Draft")
        self.assertEqual(frappe.db.count(
            "CCPC Center Mapping Scope",
            {"company": COMPANY, "beneficiary_department": self.department},
        ), 1)
        with self.assertRaisesRegex(MappingPolicyError, "No approved eligible Center"):
            self._resolve()

    def test_e_unsaved_voucher_provenance_tamper_denied_without_post(self):
        slip = frappe._dict({"name": "PR46 unsaved synthetic slip",
                            "company": COMPANY, "ccpc_material_use": "Routine Maintenance"})
        # new_doc sets Frappe's local/new-document flag; get_doc(dict)
        # can construct an unsaved document without that flag in v16.
        before = frappe.db.count("Stock Entry")
        entry = frappe.new_doc("Stock Entry")
        entry.append("items", {"item_code": ITEM, "withdrawal_slip_item": SOURCE})
        self.assertTrue(entry.is_new())  # deliberately never insert or submit
        with self._source():
            runtime.assign_original_issue_b_c(entry, slip)
            self.assertEqual(entry.items[0].cost_center, self.center)
            self.assertEqual(entry.items[0].ccpc_center_assignment_source, "Company Default")
            self.assertFalse(entry.items[0].ccpc_center_mapping_revision)
            runtime.validate_original_issue_b_c(entry, slip)
            entry.items[0].ccpc_center_assignment_source = "Signed Department Revision"
            with self.assertRaisesRegex(
                MappingPolicyError, "revision provenance was changed",
            ):
                runtime.validate_original_issue_b_c(entry, slip)
        self.assertTrue(entry.is_new())
        if entry.name:
            self.assertFalse(frappe.db.exists("Stock Entry", entry.name))
        self.assertEqual(frappe.db.count("Stock Entry"), before)
        self.assertEqual(frappe.db.count("Stock Entry", {"withdrawal_slip": slip.name}), 0)

    def test_f_missing_expense_scope_denied_before_default_issue(self):
        # No signed Expense revision for this unique synthetic Item Group.
        unsigned_group = frappe.get_doc({
            "doctype": "Item Group",
            "item_group_name": "PR46 Unsigned Expense " + frappe.generate_hash(length=10),
            "parent_item_group": "All Item Groups",
            "is_group": 0,
        }).insert(ignore_permissions=True)
        with self.assertRaises(MappingPolicyError):
            self._resolve(group=unsigned_group.name)

    def test_g_other_company_cost_center_cannot_cross_into_source_company(self):
        # ERPNext supplies a SECOND synthetic Company in Sales Invoice fixtures.
        self.load_test_records("Sales Invoice")
        self.assertTrue(frappe.db.exists("Company", OTHER_COMPANY))
        other_center = frappe.db.get_value(
            "Cost Center",
            {"company": OTHER_COMPANY, "is_group": 0, "disabled": 0}, "name",
        )
        self.assertTrue(other_center)
        self.assertNotEqual(other_center, self.center)
        self.assertEqual(frappe.db.get_value(
            "Cost Center", other_center, "company",
        ), OTHER_COMPANY)
        # First deny changed live default against the reviewed Company allowlist.
        frappe.db.set_value("Company", COMPANY, "cost_center", other_center)
        with self.assertRaisesRegex(
            MappingPolicyError, "Company default Cost Center is not the authorized",
        ):
            self._resolve()
        # Even if the allowlist were misconfigured, the locked master ownership
        # still prevents using a different Company's leaf Cost Center.
        allocation.COMPANY_DEFAULT_COST_CENTERS[COMPANY] = other_center
        with self.assertRaisesRegex(
            MappingPolicyError, "Company default Cost Center must be an enabled Company-owned leaf",
        ):
            self._resolve()


if __name__ == "__main__":
    import unittest
    unittest.main()
