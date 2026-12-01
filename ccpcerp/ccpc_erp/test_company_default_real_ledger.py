# Copyright (c) 2026, CCPC and contributors
"""PR46 synthetic real-ledger acceptance for Company default Cost Centers.

Reuses the reviewed Phase 1 stock fixtures and workflow/ledger assertions.
Only fixture Company/Item Group labels are adapted in process; no resolver,
permission, posting or ledger mocks. The rollback case injects a failure after
native posting and rolls back its SQL savepoint. No external session/concurrency
claim. Never run on persistent DEVELOPMENT or PRODUCTION.
"""
from unittest.mock import patch

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ccpcerp.ccpc_erp import bc_issue_allocation as allocation
from ccpcerp.ccpc_erp import bc_issue_runtime as runtime
from ccpcerp.ccpc_erp import test_finance_withdrawal_billing_bridge_disposable as finance
from ccpcerp.ccpc_erp import test_phase1_withdrawal_disposable as phase1
from ccpcerp.ccpc_erp import withdrawal_slip_stock as issuance
from ccpcerp.ccpc_erp.bc_mapping_policy import MappingPolicyError
from ccpcerp.ccpc_erp.ci_company_default_pr46_site_guard import assert_disposable_pr46_site
from ccpcerp.ccpc_erp.doctype.withdrawal_slip import test_withdrawal_real_ledger_integration as ledger
from ccpcerp.ccpc_erp.report.ccpc_department_material_consumption import (
    ccpc_department_material_consumption as report,
)
from ccpcerp.ccpc_erp.withdrawal_slip_stock import issue_withdrawal_slip

ACCOUNT = phase1.ACCOUNT
ITEM_GROUP = phase1.ITEM_GROUP
STOCK_UOM = phase1.STOCK_UOM
SUPERVISOR = phase1.SUPERVISOR


class TestCompanyDefaultRealLedger(ERPNextTestSuite):
    _verify_genuine_finance_workflow = True
    _set_up_stock = ledger.TestWithdrawalRealLedgerIntegration._set_up_stock
    _bin_qty = ledger.TestWithdrawalRealLedgerIntegration._bin_qty
    _actor = finance.TestFinanceWithdrawalBillingBridgeDisposable._actor
    _approve_signed = finance.TestFinanceWithdrawalBillingBridgeDisposable._approve_signed
    _review_slip = phase1.TestPhase1WithdrawalDisposable._review_slip
    _inventory_and_ledger_counts = phase1.TestPhase1WithdrawalDisposable._inventory_and_ledger_counts

    def setUp(self):
        assert_disposable_pr46_site(
            getattr(frappe.local, "site", None),
            db_host=frappe.conf.get("db_host"),
            db_type=frappe.conf.get("db_type", "mariadb"),
        )
        super().setUp()
        self.addCleanup(frappe.set_user, "Administrator")
        self._set_up_stock()
        self.material_use = "Routine Maintenance"
        ledger.enable_synthetic_maintenance_policy(self)
        self._actor(SUPERVISOR, "Withdrawal Slip Requestor")
        self.center = frappe.db.get_value(
            "Cost Center", {"company": ledger.COMPANY, "is_group": 0, "disabled": 0}, "name"
        )
        self.assertTrue(self.center)
        original = dict(allocation.COMPANY_DEFAULT_COST_CENTERS)
        self.addCleanup(
            lambda: allocation.COMPANY_DEFAULT_COST_CENTERS.clear()
            or allocation.COMPANY_DEFAULT_COST_CENTERS.update(original)
        )
        allocation.COMPANY_DEFAULT_COST_CENTERS.clear()
        allocation.COMPANY_DEFAULT_COST_CENTERS[ledger.COMPANY] = self.center
        self.assertIs(runtime.COMPANY_DEFAULT_COST_CENTERS, allocation.COMPANY_DEFAULT_COST_CENTERS)
        frappe.db.set_value("Company", ledger.COMPANY, "cost_center", self.center)
        frappe.clear_cache(doctype="Company")
        self.assertEqual(frappe.db.get_value("Company", ledger.COMPANY, "cost_center"), self.center)
        self.assertEqual(frappe.db.count("CCPC Center Mapping Scope", {
            "company": ledger.COMPANY, "beneficiary_department": self.department,
        }), 0, "Company-default test must not reuse a signed or draft Center scope")

    def tearDown(self):
        frappe.set_user("Administrator")
        super().tearDown()

    def _sign_expense_only(self):
        self._actor(finance.MAKER, "CCPC Mapping Preparer")
        self._actor(finance.CHECKER, "CCPC Accounting Mapping Approver")
        revision = self._approve_signed("Expense", ITEM_GROUP, ACCOUNT)
        frappe.set_user("Administrator")
        self.assertEqual(frappe.db.count("CCPC Center Mapping Scope", {
            "company": ledger.COMPANY, "beneficiary_department": self.department,
        }), 0)
        return revision

    def test_actual_issue_reconciles_with_ledger_and_department_report_once(self):
        expense_revision = self._sign_expense_only()
        slip = self._review_slip()
        self.assertFalse(frappe.has_permission("Stock Entry", "create"))
        self.assertEqual(frappe.session.user, ledger.ISSUER)
        result = issue_withdrawal_slip(slip.name)
        self.assertEqual(result["submitted"], 1)

        frappe.set_user("Administrator")
        stock = frappe.get_doc("Stock Entry", result["name"])
        self.assertEqual(stock.docstatus, 1)
        self.assertEqual(stock.purpose, "Material Issue")
        self.assertEqual(stock.company, ledger.COMPANY)
        self.assertEqual(stock.department, self.department)
        self.assertEqual(len(stock.items), 1)
        detail = stock.items[0]
        self.assertEqual(detail.withdrawal_slip_item, slip.items[0].name)
        self.assertEqual(detail.department, self.department)
        self.assertEqual(detail.expense_account, ACCOUNT)
        self.assertEqual(detail.cost_center, self.center)
        self.assertEqual(detail.ccpc_expense_mapping_revision, expense_revision)
        self.assertFalse(detail.ccpc_center_mapping_revision)
        self.assertEqual(detail.ccpc_center_assignment_source, "Company Default")
        self.assertEqual(detail.stock_uom, STOCK_UOM)

        # Use actual submitted and independently loaded prior document snapshots.
        # Invoke the real application hook directly so the explicit guard is
        # tested independently of Frappe's field-level allow_on_submit checks.
        # Never save the attempted edits, even on the disposable site.
        before = frappe.get_doc("Stock Entry", stock.name)
        self.assertEqual(before.items[0].ccpc_center_assignment_source, "Company Default")
        with patch.object(stock, "get_doc_before_save", return_value=before):
            issuance.validate_submitted_issue_equipment_snapshot(stock)
            for forged in ("Signed Department Revision", "", None):
                with self.subTest(forged_source=forged):
                    detail.ccpc_center_assignment_source = forged
                    with self.assertRaisesRegex(
                        frappe.ValidationError,
                        "financial mapping provenance cannot be modified",
                    ):
                        issuance.validate_submitted_issue_equipment_snapshot(stock)
            detail.ccpc_center_assignment_source = "Company Default"
            issuance.validate_submitted_issue_equipment_snapshot(stock)
        self.assertEqual(frappe.db.get_value(
            "Stock Entry Detail", detail.name, "ccpc_center_assignment_source",
        ), "Company Default")

        voucher = {"voucher_type": "Stock Entry", "voucher_no": stock.name, "is_cancelled": 0}
        sle = frappe.get_all("Stock Ledger Entry", filters=voucher,
                             fields=["company", "warehouse", "voucher_detail_no", "actual_qty",
                                     "stock_value_difference"])
        self.assertEqual(len(sle), 1)
        self.assertEqual(sle[0].company, ledger.COMPANY)
        self.assertEqual(sle[0].warehouse, ledger.WAREHOUSE)
        self.assertEqual(sle[0].voucher_detail_no, detail.name)
        self.assertEqual(sle[0].actual_qty, -ledger.QTY_ISSUED)
        value = ledger.QTY_ISSUED * ledger.UNIT_RATE
        self.assertAlmostEqual(sle[0].stock_value_difference, -value, places=2)
        self.assertEqual(self._bin_qty(), ledger.QTY_RECEIVED - ledger.QTY_ISSUED)

        gl = frappe.get_all("GL Entry", filters=voucher,
                            fields=["company", "account", "cost_center", "department", "debit", "credit"])
        self.assertTrue(all(row.company == ledger.COMPANY for row in gl))
        expenses = [row for row in gl if row.account == ACCOUNT]
        self.assertEqual(len(expenses), 1)
        self.assertEqual(expenses[0].cost_center, self.center)
        self.assertEqual(expenses[0].department, self.department)
        self.assertAlmostEqual(expenses[0].debit, value, places=2)
        self.assertEqual(expenses[0].credit, 0)
        self.assertEqual(len(gl), 2)
        inventory = next(row for row in gl if row.account != ACCOUNT)
        self.assertEqual(frappe.db.get_value("Account", inventory.account, "account_type"), "Stock")
        self.assertAlmostEqual(sum(row.debit for row in gl), value, places=2)
        self.assertAlmostEqual(sum(row.credit for row in gl), value, places=2)

        _, rows = report.execute({"company": ledger.COMPANY, "department": self.department,
                                  "from_date": stock.posting_date, "to_date": stock.posting_date})
        issue_rows = [row for row in rows if row["withdrawal_slip"] == slip.name]
        self.assertEqual(len(issue_rows), 1)
        row = issue_rows[0]
        self.assertEqual(row["stock_entry_detail"], detail.name)
        self.assertEqual(row["issuing_company"], ledger.COMPANY)
        self.assertEqual(row["issuing_currency"], frappe.db.get_value("Company", stock.company, "default_currency"))
        self.assertEqual(row["beneficiary_department_at_issue"], self.department)
        self.assertEqual(row["stock_uom"], STOCK_UOM)
        self.assertEqual(row["issued_qty"], ledger.QTY_ISSUED)
        self.assertEqual(row["sle_issued_qty"], -sle[0].actual_qty)
        self.assertAlmostEqual(row["gross_sle_issue_value"], -sle[0].stock_value_difference, places=2)
        self.assertEqual(row["source_quality"], "OK")
        slip.reload()
        self.assertEqual(slip.status, "Fully Issued")
        self.assertEqual(slip.issued_by, ledger.ISSUER)
        self.assertEqual(slip.items[0].issued_qty, ledger.QTY_ISSUED)

        before = self._inventory_and_ledger_counts(slip)
        frappe.set_user(ledger.ISSUER)
        with self.assertRaisesRegex(frappe.ValidationError, "Stockroom Review|already has"):
            issue_withdrawal_slip(slip.name)
        self.assertEqual(self._inventory_and_ledger_counts(slip), before)
        self.assertEqual(before[1], 1)

    def test_wrong_role_and_missing_mapping_leave_inventory_and_gl_untouched(self):
        slip = self._review_slip()
        before = self._inventory_and_ledger_counts(slip)
        frappe.set_user(SUPERVISOR)
        with self.assertRaisesRegex(frappe.PermissionError, "Only Stockroom users"):
            issue_withdrawal_slip(slip.name)
        frappe.set_user(ledger.ISSUER)
        with self.assertRaises(MappingPolicyError):
            issue_withdrawal_slip(slip.name)
        self.assertEqual(self._inventory_and_ledger_counts(slip), before)

    def test_posting_failure_rolls_back_stock_issue_ledgers_and_slip(self):
        self._sign_expense_only()
        slip = self._review_slip()
        before = self._inventory_and_ledger_counts(slip)
        posting = []
        original = issuance.sync_withdrawal_slip_issue_status

        def fail_after_posting(stock, method):
            original(stock, method)
            posting.append((
                self._inventory_and_ledger_counts(slip),
                frappe.db.get_value("Withdrawal Slip", slip.name, "status"),
            ))
            raise frappe.ValidationError("Synthetic failure after native ledger posting")

        frappe.db.savepoint("phase1_post_failure")
        try:
            with patch.object(issuance, "sync_withdrawal_slip_issue_status", fail_after_posting):
                with self.assertRaisesRegex(frappe.ValidationError, "Synthetic failure"):
                    issue_withdrawal_slip(slip.name)
        finally:
            frappe.db.rollback(save_point="phase1_post_failure")

        posted_counts = (before[0] - ledger.QTY_ISSUED, 1, before[2] + 1, before[3] + 2)
        self.assertEqual(posting, [(posted_counts, "Fully Issued")])
        self.assertEqual(self._inventory_and_ledger_counts(slip), before)
        slip.reload()
        self.assertEqual(slip.status, "Stockroom Review")
        self.assertEqual(slip.items[0].issued_qty, 0)
        self.assertEqual(issue_withdrawal_slip(slip.name)["submitted"], 1)

    def test_cancelled_issue_excluded_and_reissue_reported_once(self):
        """A cancelled issue must leave no consumption row; replacement is counted once."""
        expense_revision = self._sign_expense_only()
        slip = self._review_slip()
        self.assertEqual(frappe.session.user, ledger.ISSUER)

        original_name = issue_withdrawal_slip(slip.name)["name"]
        frappe.set_user("Administrator")
        original = frappe.get_doc("Stock Entry", original_name)
        filters = {
            "company": ledger.COMPANY,
            "department": self.department,
            "from_date": original.posting_date,
            "to_date": original.posting_date,
        }
        _, initial_rows = report.execute(filters)
        initial = [row for row in initial_rows if row["withdrawal_slip"] == slip.name]
        self.assertEqual(len(initial), 1)
        self.assertEqual(initial[0]["stock_entry"], original_name)

        # Use genuine ERPNext cancellation and CCPC on_cancel hooks, never
        # manually change docstatus or purge historical ledger entries.
        original.cancel()
        self.assertEqual(original.docstatus, 2)
        self.assertEqual(self._bin_qty(), ledger.QTY_RECEIVED)
        slip.reload()
        self.assertEqual(slip.status, "Stockroom Review")
        self.assertEqual(slip.items[0].issued_qty, 0)

        _, cancelled_rows = report.execute(filters)
        self.assertEqual(
            [row for row in cancelled_rows if row["withdrawal_slip"] == slip.name],
            [],
            "Cancelled voucher must not remain in Department consumption",
        )
        for doctype in ("Stock Ledger Entry", "GL Entry"):
            self.assertEqual(
                frappe.db.count(doctype, {
                    "voucher_type": "Stock Entry",
                    "voucher_no": original_name,
                    "is_cancelled": 0,
                }),
                0,
                f"Cancelled {doctype} must have no active original rows",
            )

        # The same approved slip may be reissued only by its independent
        # Stockroom issuer; the preparer/self-approval policy is unchanged.
        frappe.set_user(ledger.ISSUER)
        replacement_name = issue_withdrawal_slip(slip.name)["name"]
        self.assertNotEqual(replacement_name, original_name)
        frappe.set_user("Administrator")
        replacement = frappe.get_doc("Stock Entry", replacement_name)
        self.assertEqual(replacement.docstatus, 1)
        self.assertEqual(replacement.company, ledger.COMPANY)
        self.assertEqual(slip.reload().ccpc_material_use, self.material_use)
        for voucher in (original, replacement):
            detail = voucher.items[0]
            self.assertEqual(detail.ccpc_expense_mapping_revision, expense_revision)
            self.assertFalse(detail.ccpc_center_mapping_revision)
            self.assertEqual(detail.ccpc_center_assignment_source, "Company Default")
        self.assertEqual(self._bin_qty(), ledger.QTY_RECEIVED - ledger.QTY_ISSUED)
        self.assertEqual(
            frappe.db.count("Stock Entry", {"withdrawal_slip": slip.name, "docstatus": 1}),
            1,
        )

        _, replacement_rows = report.execute(filters)
        actual = [row for row in replacement_rows if row["withdrawal_slip"] == slip.name]
        self.assertEqual(len(actual), 1, "Replacement must appear exactly once")
        row = actual[0]
        self.assertEqual(row["stock_entry"], replacement_name)
        self.assertEqual(row["stock_entry_detail"], replacement.items[0].name)
        self.assertEqual(row["beneficiary_department_at_issue"], self.department)
        self.assertEqual(row["issuing_company"], ledger.COMPANY)
        self.assertEqual(row["stock_uom"], STOCK_UOM)
        self.assertEqual(row["issued_qty"], ledger.QTY_ISSUED)
        self.assertEqual(row["sle_issued_qty"], ledger.QTY_ISSUED)
        self.assertAlmostEqual(
            row["gross_sle_issue_value"], ledger.QTY_ISSUED * ledger.UNIT_RATE, places=2
        )
        self.assertEqual(row["source_quality"], "OK")
        self.assertNotIn(original_name, [r["stock_entry"] for r in actual])

        active_sle = frappe.get_all(
            "Stock Ledger Entry",
            filters={"voucher_type": "Stock Entry", "voucher_no": replacement_name, "is_cancelled": 0},
            fields=["voucher_detail_no", "actual_qty", "stock_value_difference"],
        )
        self.assertEqual(len(active_sle), 1)
        self.assertEqual(active_sle[0].voucher_detail_no, replacement.items[0].name)
        self.assertAlmostEqual(active_sle[0].actual_qty, -ledger.QTY_ISSUED, places=5)
        self.assertAlmostEqual(
            row["gross_sle_issue_value"], -active_sle[0].stock_value_difference, places=2
        )
        active_expense = frappe.get_all(
            "GL Entry",
            filters={"voucher_type": "Stock Entry", "voucher_no": replacement_name,
                     "account": ACCOUNT, "is_cancelled": 0},
            fields=["debit", "credit", "cost_center", "department"],
        )
        self.assertEqual(len(active_expense), 1)
        self.assertEqual(active_expense[0].cost_center, self.center)
        self.assertEqual(active_expense[0].department, self.department)
        self.assertAlmostEqual(
            active_expense[0].debit, row["gross_sle_issue_value"], places=2
        )
        self.assertAlmostEqual(active_expense[0].credit, 0, places=2)
