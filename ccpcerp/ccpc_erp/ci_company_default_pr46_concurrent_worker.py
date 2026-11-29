# Copyright (c) 2026, CCPC and contributors
# See license.txt
"""PR46-only spawned Company-default worker; no ERPNext test-data imports.

Never invoke this helper outside the explicitly allowed disposable CI site.
"""

import os
from pathlib import Path

import frappe


COMPANY = "_Test Company"
ITEM_GROUP = "_Test Item Group"
SECOND_ISSUER = "ci-pr46-stockroom-peer@invalid.test"


def pr46_concurrent_issue_worker(slot, site, sites_path, slip_name, issuer, center, department, result_queue):
    """In a spawned process: separate Frappe site, MariaDB connection and commit.

    A test-only wrapper instruments entry to the ORIGINAL row-lock method.
    It neither bypasses the lock nor mocks Stock Entry / stock / GL posting.
    """
    try:
        from ccpcerp.ccpc_erp.ci_company_default_pr46_site_guard import assert_disposable_pr46_site
        assert_disposable_pr46_site(site, db_host="127.0.0.1", db_type="mariadb")
        if (os.environ.get("CCPC_ALLOW_PR46_CONCURRENCY") != "synthetic-ci-only"
                or not os.environ.get("BENCH_DIR")
                or Path(sites_path).resolve() != (Path(os.environ["BENCH_DIR"]) / "sites").resolve()
                or issuer not in ("ci-stockroom-integration@invalid.test", SECOND_ISSUER)):
            raise RuntimeError("Concurrent worker restricted to exact PR46 disposable CI bench and actors")
        frappe.init(site=site, sites_path=sites_path, force=True)
        assert_disposable_pr46_site(
            getattr(frappe.local, "site", None),
            db_host=frappe.conf.get("db_host"),
            db_type=frappe.conf.get("db_type", "mariadb"),
        )
        frappe.connect()
        frappe.set_user(issuer)
        # Spawn does not inherit the parent's in-process synthetic labels.
        # Adapt ONLY fixture labels; all authorization, row locks, source
        # resolution, stock posting and GL hooks remain the actual code.
        from ccpcerp.ccpc_erp import bc_issue_allocation as allocation
        from ccpcerp.ccpc_erp import bc_issue_runtime as runtime
        from ccpcerp.ccpc_erp import phase1_maintenance_use as maintenance
        from ccpcerp.ccpc_erp import withdrawal_slip_stock as issue_module
        if runtime.COMPANY_DEFAULT_COST_CENTERS is not allocation.COMPANY_DEFAULT_COST_CENTERS:
            raise AssertionError("Unexpected Company default policy identity")
        allocation.COMPANY_DEFAULT_COST_CENTERS.clear()
        allocation.COMPANY_DEFAULT_COST_CENTERS[COMPANY] = center
        maintenance.PILOT_COMPANY = COMPANY
        maintenance.PILOT_ITEM_GROUP = ITEM_GROUP
        maintenance.PILOT_BENEFICIARY = department
        issue_module.PILOT_COMPANY = COMPANY
        issue_module.PILOT_ITEM_GROUP = ITEM_GROUP
        if frappe.session.user != issuer or "Stockroom Personnel" not in frappe.get_roles(issuer):
            raise AssertionError("Synthetic worker is not its assigned Stockroom actor")
        if frappe.has_permission("Stock Entry", "create"):
            raise AssertionError("Worker must not have broad Stock Entry creation rights")
        # Deadlock/long-wait fail-closed; do not allow an indefinite CI hang.
        frappe.db.sql("SET SESSION innodb_lock_wait_timeout=15")
        db_connection_id = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])

        original_lock = issue_module._lock_withdrawal_slip
        reported_initial_attempt = False

        def report_actual_lock_attempt(locked_slip):
            nonlocal reported_initial_attempt
            if locked_slip != slip_name:
                raise AssertionError("Worker attempted to lock the wrong Withdrawal Slip")
            # issue_withdrawal_slip locks once directly and may lock AGAIN via
            # Stock Entry.before_submit. Instrument the FIRST attempt only;
            # every real production lock invocation still calls original_lock.
            if not reported_initial_attempt:
                reported_initial_attempt = True
                result_queue.put(("attempt", slot, db_connection_id))
            return original_lock(locked_slip)

        issue_module._lock_withdrawal_slip = report_actual_lock_attempt
        try:
            result = issue_module.issue_withdrawal_slip(slip_name)
            if result.get("submitted") != 1:
                raise AssertionError("Issuer did not return submitted=1")
            frappe.db.commit()
            result_queue.put(("success", slot, result["name"]))
        except frappe.QueryDeadlockError as exc:
            # MariaDB 11.8 may reject the competing stale snapshot with
            # ER_CHECKREAD (1020), rather than returning the newer Slip row.
            # Do NOT treat arbitrary deadlocks or DB errors as a test pass.
            # This is a test-only fresh retry after rollback, NOT a production
            # automatic retry. It must be denied by the actual issuance guard.
            message = str(exc)
            frappe.db.rollback()
            if not (
                reported_initial_attempt
                and "(1020," in message
                and "Record has changed since last read in table 'tabWithdrawal Slip'" in message
            ):
                raise
            print("PR46 worker", slot, "observed Slip snapshot conflict 1020; rolled back before fresh retry", flush=True)
            try:
                issue_module.issue_withdrawal_slip(slip_name)
            except frappe.ValidationError as retry_exc:
                frappe.db.rollback()
                result_queue.put(("rejected", slot, str(retry_exc)[:500]))
            else:
                frappe.db.rollback()
                raise AssertionError("Fresh retry after Slip snapshot conflict unexpectedly allowed issuance")
        except frappe.ValidationError as exc:
            frappe.db.rollback()
            result_queue.put(("rejected", slot, str(exc)[:500]))
        finally:
            issue_module._lock_withdrawal_slip = original_lock
    except Exception as exc:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
        result_queue.put(("error", slot, type(exc).__name__ + ": " + str(exc)[:500]))
    finally:
        if getattr(frappe.local, "initialised", False):
            frappe.destroy()

