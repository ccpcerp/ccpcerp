"""Disposable CI-only database exercise. Never run on an operating site."""
import os
from datetime import date

import frappe

SITE = "ci-department-dimension.localhost"


def _guard():
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("GITHUB_REPOSITORY") == "ccpcerp/ccpcerp"
    assert os.environ.get("GITHUB_REF") == "refs/heads/fix/phase1-department-dimension-2026-12-03"
    assert os.environ.get("GITHUB_RUN_ATTEMPT") == "1"
    assert frappe.local.site == SITE
    assert frappe.conf.db_host == "127.0.0.1"
    assert int(frappe.conf.db_port or 3306) == 3306
    assert frappe.conf.redis_cache == "redis://127.0.0.1:13000"
    assert frappe.conf.redis_queue == "redis://127.0.0.1:11000"


def _queue_snapshot():
    from frappe.utils.background_jobs import get_queue
    return {name: tuple(sorted(get_queue(name).job_ids))
            for name in ("short", "default", "long")}


def _field_snapshot():
    return frappe.get_all(
        "Custom Field", filters={"fieldname": "department"},
        fields=["name", "dt", "fieldtype", "options"], order_by="name",
    )


def run():
    from ccpcerp.patches.v1_0 import create_department_accounting_dimension as repair

    frappe.init(site=SITE, sites_path=".")
    try:
        _guard()
        frappe.connect()
        frappe.set_user("Administrator")
        assert not frappe.in_test, "Exercise normal native controller, not test shortcut."
        assert "erpnext" in frappe.get_installed_apps()
        assert "ccpcerp" in frappe.get_installed_apps()
        targets = sorted(set(repair.get_doctypes_with_dimensions()))
        assert len(targets) == 53 and repair.REQUIRED.issubset(targets)
        assert repair._existing_dimension() is None
        assert repair.REQUIRED.issubset(repair._missing_fields(targets))
        assert repair._budget_options().count("Department") == 0
        print("PASS: synthetic site has missing Department posting prerequisite", flush=True)

        queued = _queue_snapshot()
        repair.execute()
        frappe.db.commit()
        assert repair._existing_dimension() is not None
        assert repair._missing_fields(targets) == []
        assert "department" in repair.get_accounting_dimensions()
        assert repair._budget_options().count("Department") == 1
        assert _queue_snapshot() == queued, "Unexpected deferred job"
        print("PASS: native synchronous creation, 53 complete targets, no deferred queue job", flush=True)

        fields = _field_snapshot()
        dimensions = frappe.get_all("Accounting Dimension", fields=["name", "fieldname"], order_by="name")
        repair.execute()
        frappe.db.commit()
        assert _field_snapshot() == fields
        assert frappe.get_all("Accounting Dimension", fields=["name", "fieldname"], order_by="name") == dimensions
        assert repair._missing_fields(targets) == []
        assert repair._budget_options().count("Department") == 1
        assert _queue_snapshot() == queued
        print("PASS: second execution preserves dimension and field identities; no duplicate job", flush=True)

        # A fresh app install does not run CCPC's after_migrate setup. The
        # production candidate already has these Withdrawal Slip link fields.
        # Provision exactly that prerequisite in this synthetic site only.
        from ccpcerp.setup import ensure_withdrawal_slip_stock_entry_fields
        ensure_withdrawal_slip_stock_entry_fields()
        frappe.db.commit()
        assert repair._missing_fields(targets) == []

        from ccpcerp.ccpc_erp.report.ccpc_department_material_consumption import ccpc_department_material_consumption as report
        params = {
            "company": "__synthetic_no_matching_company__",
            "department": "__synthetic_no_matching_department__",
            "from_date": date(2026, 12, 1),
            "to_date": date(2026, 12, 31),
            "row_limit": 1001,
        }
        for use_department in (False, True):
            assert frappe.db.sql(report._source_sql(use_department), params, as_dict=True) == []
        frappe.db.rollback()
        print("PASS: both actual material consumption SQL variants execute on empty synthetic data", flush=True)
    finally:
        frappe.destroy()


if __name__ == "__main__":
    run()
