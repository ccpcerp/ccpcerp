# Copyright (c) 2026, CCPC and contributors
"""Synthetic concurrent Chromium HTTP issuance; commits ONLY on disposable CI.
Two independent Frappe processes, distinct Stockroom users, real SQL row lock,
and independently read committed stock and GL. Run last on the fresh CI site.
"""
import multiprocessing
import os
from queue import Empty
from frappe.utils import flt
from ccpcerp.ccpc_erp.ci_company_default_browser_worker import (
    browser_issue_worker, SECOND_ISSUER,
)

import frappe
from erpnext.tests.utils import ERPNextTestSuite

from ccpcerp.ccpc_erp import bc_issue_allocation as allocation
from ccpcerp.ccpc_erp import bc_issue_runtime as runtime
from ccpcerp.ccpc_erp import test_finance_withdrawal_billing_bridge_disposable as finance
from ccpcerp.ccpc_erp import test_phase1_withdrawal_disposable as phase1
from ccpcerp.ccpc_erp import withdrawal_slip_stock as issuance
from ccpcerp.ccpc_erp.bc_mapping_policy import MappingPolicyError
from ccpcerp.ccpc_erp.ci_company_default_browser_guard import assert_browser_site
from ccpcerp.ccpc_erp.doctype.withdrawal_slip import test_withdrawal_real_ledger_integration as ledger
from ccpcerp.ccpc_erp.report.ccpc_department_material_consumption import (
    ccpc_department_material_consumption as report,
)
from ccpcerp.ccpc_erp.withdrawal_slip_stock import issue_withdrawal_slip

ACCOUNT = phase1.ACCOUNT
ITEM_GROUP = phase1.ITEM_GROUP
STOCK_UOM = phase1.STOCK_UOM
SUPERVISOR = phase1.SUPERVISOR


class TestCompanyDefaultBrowserRace(ERPNextTestSuite):
    _verify_genuine_finance_workflow = True
    _set_up_stock = ledger.TestWithdrawalRealLedgerIntegration._set_up_stock
    _independent_sql_snapshot = ledger.TestWithdrawalRealLedgerIntegration._independent_sql_snapshot
    _bin_qty = ledger.TestWithdrawalRealLedgerIntegration._bin_qty
    _actor = finance.TestFinanceWithdrawalBillingBridgeDisposable._actor
    _approve_signed = finance.TestFinanceWithdrawalBillingBridgeDisposable._approve_signed
    _review_slip = phase1.TestPhase1WithdrawalDisposable._review_slip
    _inventory_and_ledger_counts = phase1.TestPhase1WithdrawalDisposable._inventory_and_ledger_counts

    def setUp(self):
        assert_browser_site(
            getattr(frappe.local, "site", None),
            db_host=frappe.conf.get("db_host"),
            db_type=frappe.conf.get("db_type", "mariadb"),
        )
        if os.environ.get("CCPC_ALLOW_BROWSER_RACE") != "synthetic-ci-only":
            raise RuntimeError("Explicit PR46 concurrent commit flag required")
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

    def test_two_browser_sessions_only_one_committed_issue(self):
        """Force two independent Frappe processes against one held parent row lock.

        The parent first commits isolated synthetic fixture data and then holds
        SELECT ... FOR UPDATE on the Slip row. The children each report that
        they reached the ORIGINAL production lock method before release.
        After releasing, only one must commit the linked Stock Entry/SLE/GL.
        """
        # setUp() rejects non-CI or wrong-branch invocation BEFORE fixture work.
        if os.environ.get("CCPC_ALLOW_BROWSER_RACE") != "synthetic-ci-only":
            raise RuntimeError("Explicit isolated concurrent-issue CI flag required")
        expense_revision = self._sign_expense_only()
        slip = self._review_slip()
        self.slip_name = slip.name
        frappe.set_user("Administrator")
        if not frappe.db.exists("User", SECOND_ISSUER):
            frappe.get_doc({
                "doctype": "User", "email": SECOND_ISSUER,
                "first_name": "PR46 Synthetic Stockroom Peer",
                "enabled": 1, "user_type": "System User", "send_welcome_email": 0,
                "roles": [{"role": "Stockroom Personnel"}],
            }).insert(ignore_permissions=True)
        issuers = {1: ledger.ISSUER, 2: SECOND_ISSUER}
        for issuer in issuers.values():
            frappe.set_user(issuer)
            self.assertIn("Stockroom Personnel", frappe.get_roles(issuer))
            self.assertFalse(frappe.has_permission("Stock Entry", "create"))
            self.assertTrue(frappe.has_permission("Withdrawal Slip", "write", doc=slip))
        frappe.set_user("Administrator")
        frappe.db.commit()  # Unique fake _Test Company fixture, CI site only.
        site = frappe.local.site
        sites_path = os.path.abspath(frappe.local.sites_path)

        # The coordinator holds the parent row, so neither worker can
        # finish its SELECT ... FOR UPDATE before BOTH reach the lock path.
        locked = frappe.db.sql(
            "SELECT name FROM `tabWithdrawal Slip` WHERE name=%s FOR UPDATE",
            (self.slip_name,),
        )
        self.assertEqual(locked[0][0], self.slip_name)

        context = multiprocessing.get_context("spawn")
        queue = context.Queue()
        replay_barrier = context.Barrier(2)
        children = [
            context.Process(
                target=browser_issue_worker,
                args=(i, site, sites_path, self.slip_name, issuers[i], self.center, self.department, queue, replay_barrier),
                daemon=False,
            )
            for i in (1, 2)
        ]
        released = False
        results = []
        try:
            for child in children:
                child.start()

            attempts = {}
            while len(attempts) != 2:
                try:
                    message = queue.get(timeout=75)
                except Empty as exc:
                    raise AssertionError("Two issuers did not both reach the row-lock path") from exc
                if message[0] != "attempt":
                    raise AssertionError("Issuer exited before reaching the lock: " + repr(message))
                self.assertNotIn(message[1], attempts)
                attempts[message[1]] = message[2]
            self.assertEqual(set(attempts), {1, 2})
            self.assertEqual(len(set(attempts.values())), 2)
            coordinator_conn_id = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
            self.assertNotIn(coordinator_conn_id, attempts.values())

            # Fail if the lock was bypassed: no issuer may complete while
            # the coordinator still holds the parent Slip row for update.
            for child in children:
                self.assertTrue(child.is_alive(), "Issuer exited while Slip row was locked")
            self.assertEqual(
                frappe.db.count(
                    "Stock Entry",
                    {"withdrawal_slip": self.slip_name, "docstatus": 1},
                ),
                0,
            )

            # Coordinator does no writes after its fixture commit, so a
            # full rollback simply RELEASES its SELECT FOR UPDATE lock.
            frappe.db.rollback()
            released = True
            while len(results) != 2:
                try:
                    message = queue.get(timeout=150)
                except Empty as exc:
                    raise AssertionError("Concurrent workers failed to finish in time") from exc
                self.assertIn(message[0], {"success", "rejected", "error"})
                results.append(message)

            for child in children:
                child.join(timeout=10)
                self.assertEqual(child.exitcode, 0)
        finally:
            if not released:
                frappe.db.rollback()
            for child in children:
                if child.is_alive():
                    child.terminate()  # Own ephemeral CI worker only.
                    child.join(timeout=5)
            queue.close()
            queue.join_thread()

        successes = [x for x in results if x[0] == "success"]
        rejected = [x for x in results if x[0] == "rejected"]
        errors = [x for x in results if x[0] == "error"]
        self.assertFalse(errors, "A worker failed outside expected validation: " + repr(errors))
        self.assertEqual(len(successes), 1, repr(results))
        self.assertEqual(len(rejected), 1, repr(results))
        self.assertRegex(rejected[0][2], r"snapshot conflict 1020|Stockroom Review policy")
        entry_name = successes[0][2]
        self.assertEqual(
            frappe.db.count("Stock Entry", {"withdrawal_slip": self.slip_name, "docstatus": 1}),
            1,
        )
        self.assertEqual(
            frappe.db.count("Stock Entry", {"withdrawal_slip": self.slip_name}),
            1,
        )
        verified = self._independent_sql_snapshot(entry_name)
        self.assertEqual(verified["entry_count"], 1)
        self.assertEqual(verified["sle_count"], 1)
        self.assertAlmostEqual(verified["sle_qty"], -ledger.QTY_ISSUED, places=5)
        self.assertAlmostEqual(verified["sle_value"], -(ledger.QTY_ISSUED * ledger.UNIT_RATE), places=2)
        self.assertAlmostEqual(verified["bin_qty"], ledger.QTY_RECEIVED - ledger.QTY_ISSUED, places=5)
        self.assertGreaterEqual(verified["gl_count"], 2)
        self.assertAlmostEqual(verified["debits"], verified["credits"], places=2)
        self.assertAlmostEqual(verified["credits"], -verified["sle_value"], places=2)
        slip = frappe.get_doc("Withdrawal Slip", self.slip_name)
        self.assertEqual(slip.status, "Fully Issued")
        self.assertAlmostEqual(flt(slip.items[0].issued_qty), ledger.QTY_ISSUED, places=5)
        self.assertEqual(slip.issued_by, issuers[successes[0][1]])
        stock = frappe.get_doc("Stock Entry", entry_name)
        self.assertEqual(stock.docstatus, 1)
        self.assertEqual(stock.company, ledger.COMPANY)
        self.assertEqual(len(stock.items), 1)
        detail = stock.items[0]
        self.assertEqual(detail.withdrawal_slip_item, slip.items[0].name)
        self.assertEqual(detail.ccpc_expense_mapping_revision, expense_revision)
        self.assertEqual(detail.ccpc_center_assignment_source, "Company Default")
        self.assertFalse(detail.ccpc_center_mapping_revision)
        self.assertEqual(detail.cost_center, self.center)
        self.assertEqual(detail.expense_account, ACCOUNT)
        self.assertEqual(frappe.db.count("CCPC Center Mapping Scope", {
            "company": ledger.COMPANY, "beneficiary_department": self.department,
        }), 0)
        gl = frappe.get_all("GL Entry", filters={
            "voucher_type": "Stock Entry", "voucher_no": entry_name, "is_cancelled": 0,
        }, fields=["company", "account", "cost_center", "department", "debit", "credit"])
        self.assertEqual(len(gl), 2)
        self.assertTrue(all(row.company == ledger.COMPANY for row in gl))
        expense, = [row for row in gl if row.account == ACCOUNT]
        self.assertEqual(expense.cost_center, self.center)
        self.assertEqual(expense.department, self.department)
        self.assertAlmostEqual(expense.debit, ledger.QTY_ISSUED * ledger.UNIT_RATE, places=2)
        self.assertEqual(expense.credit, 0)
        from unittest.mock import patch
        before = frappe.get_doc("Stock Entry", stock.name)
        with patch.object(stock, "get_doc_before_save", return_value=before):
            issuance.validate_submitted_issue_equipment_snapshot(stock)
            detail.ccpc_center_assignment_source = "Signed Department Revision"
            with self.assertRaisesRegex(frappe.ValidationError, "financial mapping provenance cannot be modified"):
                issuance.validate_submitted_issue_equipment_snapshot(stock)
            detail.ccpc_center_assignment_source = "Company Default"
            issuance.validate_submitted_issue_equipment_snapshot(stock)
        self.assertEqual(frappe.db.get_value("Stock Entry Detail", detail.name,
                         "ccpc_center_assignment_source"), "Company Default")
        print("PASS: two authenticated Chromium sessions; one committed Company-default issue; explicit replay denied; provenance immutable")

