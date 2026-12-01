# Copyright (c) 2026, CCPC and contributors
# See license.txt
"""Browser race worker: genuine WSGI HTTP with a real Chromium session.

Never invoke this helper outside the explicitly allowed disposable CI site.
"""

import os
from pathlib import Path

import frappe


COMPANY = "_Test Company"
ITEM_GROUP = "_Test Item Group"
SECOND_ISSUER = "ci-pr46-stockroom-peer@invalid.test"


def browser_issue_worker(slot, site, sites_path, slip_name, issuer, center, department, result_queue, replay_barrier):
    """In a spawned process: separate Frappe site, MariaDB connection and commit.

    A test-only wrapper instruments entry to the ORIGINAL row-lock method.
    It neither bypasses the lock nor mocks Stock Entry / stock / GL posting.
    """
    try:
        from ccpcerp.ccpc_erp.ci_company_default_browser_guard import assert_browser_site
        assert_browser_site(site, db_host="127.0.0.1", db_type="mariadb")
        if (os.environ.get("CCPC_ALLOW_BROWSER_RACE") != "synthetic-ci-only"
                or not os.environ.get("BENCH_DIR")
                or Path(sites_path).resolve() != (Path(os.environ["BENCH_DIR"]) / "sites").resolve()
                or issuer not in ("ci-stockroom-integration@invalid.test", SECOND_ISSUER)):
            raise RuntimeError("Concurrent worker restricted to exact browser disposable CI bench and actors")
        frappe.init(site=site, sites_path=sites_path, force=True)
        assert_browser_site(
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
        import json
        import subprocess
        import threading
        from frappe import app as frappe_app
        from frappe.auth import CookieManager, LoginManager
        from frappe.sessions import get_csrf_token
        from frappe.utils import set_request
        from werkzeug.serving import make_server

        frappe_app._sites_path = sites_path
        frappe_app._site = site
        server = make_server("127.0.0.1", 0, frappe_app.application)
        origin = f"http://127.0.0.1:{server.server_port}"
        set_request(path="/", method="GET", base_url=origin)
        frappe.local.cookie_manager = CookieManager()
        frappe.local.login_manager = LoginManager()
        frappe.local.login_manager.login_as(issuer)
        sid = frappe.session.sid
        token = get_csrf_token()
        frappe.local.session_obj.update(force=True)
        frappe.db.commit()
        assert sid and sid != "Guest" and token
        assert not frappe.conf.get("ignore_csrf")
        frappe.destroy()

        original_lock = issue_module._lock_withdrawal_slip
        attempted = False
        snapshot_conflict = False

        def observed_lock(target):
            nonlocal attempted, snapshot_conflict
            assert target == slip_name and frappe.session.user == issuer
            assert not frappe.has_permission("Stock Entry", "create")
            if not attempted:
                frappe.db.sql("SET SESSION innodb_lock_wait_timeout=45")
                connection = int(frappe.db.sql("SELECT CONNECTION_ID()")[0][0])
                attempted = True
                result_queue.put(("attempt", slot, connection))
            try:
                return original_lock(target)
            except frappe.QueryDeadlockError as exc:
                snapshot_conflict = (
                    "(1020," in str(exc)
                    and "Record has changed since last read in table 'tabWithdrawal Slip'" in str(exc)
                )
                raise

        issue_module._lock_withdrawal_slip = observed_lock
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            script = Path(os.environ["GITHUB_WORKSPACE"]) / "tests/phase1-finance-ui/company-default-browser-race.cjs"
            def browser_post():
                proc = subprocess.run(
                    ["node", str(script)],
                    input=json.dumps(dict(origin=origin, site=site, sid=sid, token=token,
                                          slip=slip_name, issuer=issuer)),
                    capture_output=True, text=True, timeout=90,
                )
                # Never dump browser stdout/stderr or session credentials.
                assert proc.returncode == 0, "Chromium probe failed"
                response = json.loads(proc.stdout)
                assert response["actor_ok"]
                return response["result"]

            first = browser_post()
            first_snapshot_conflict = snapshot_conflict
            assert attempted
            # Wait for BOTH original HTTP responses before the explicit
            # second test action. The second browser uses the same session.
            replay_barrier.wait(timeout=60)
            replay = browser_post()
            assert replay["status"] != 200 and replay["policy"], "Explicit replay not denied"
            if first["status"] == 200:
                assert first["submitted"] == 1 and first["name"]
                result_queue.put(("success", slot, first["name"]))
            elif first["policy"] or (
                first_snapshot_conflict and first["type"] == "QueryDeadlockError"
            ):
                reason = "snapshot conflict 1020" if first_snapshot_conflict else "Stockroom Review policy"
                print(f"Browser loser HTTP {first['status']} {first['type']}; {reason}; explicit replay denied", flush=True)
                result_queue.put(("rejected", slot, reason))
            else:
                raise AssertionError(f"Unexpected HTTP error {first['status']} {first['type']}")
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
            issue_module._lock_withdrawal_slip = original_lock
    except Exception as exc:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
        result_queue.put(("error", slot, type(exc).__name__ + ": " + str(exc)[:300]))
    finally:
        if getattr(frappe.local, "initialised", False):
            frappe.destroy()
