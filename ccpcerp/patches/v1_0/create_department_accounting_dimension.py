"""Ensure the Department posting/report prerequisite via ERPNext's native API.

Run only in a serialized migration or a separately authorized offline schema
repair. No business rows, defaults, permissions or existing fields are changed.
DDL can commit implicitly: preserve partial state on failure; do not assume
transaction rollback reverses schema changes.
"""
from unittest.mock import patch

import frappe
from frappe import _
from erpnext.accounts.doctype.accounting_dimension.accounting_dimension import (
    AccountingDimension,
    get_accounting_dimensions,
    get_doctypes_with_dimensions,
    make_dimension_in_accounting_doctypes,
)

IDENTITY = {
    "name": "Department",
    "label": "Department",
    "fieldname": "department",
    "document_type": "Department",
    "disabled": 0,
}
REQUIRED = {"Stock Entry", "Stock Entry Detail", "GL Entry"}


def _fail(message):
    frappe.throw(_(message), frappe.ValidationError)


def _existing_dimension():
    candidates = [
        row for row in frappe.get_all("Accounting Dimension", fields=list(IDENTITY))
        if any(row.get(k) == v for k, v in IDENTITY.items() if k != "disabled")
    ]
    if len(candidates) > 1:
        _fail("Conflicting Department Accounting Dimensions; review required.")
    if not candidates:
        return None
    row = candidates[0]
    if any(row.get(k) != v for k, v in IDENTITY.items()):
        _fail("Existing Department Accounting Dimension has conflicting identity or status.")
    doc = frappe.get_doc("Accounting Dimension", row.name)
    if doc.get("dimension_defaults"):
        _fail("Existing Department dimension defaults require review; no settings changed.")
    return doc


def _columns(doctype):
    return frappe.db.sql(
        """SELECT DATA_TYPE, CHARACTER_MAXIMUM_LENGTH
           FROM information_schema.COLUMNS
           WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
             AND COLUMN_NAME = 'department'""",
        ("tab" + doctype,),
    )


def _missing_fields(targets):
    missing = []
    for dt in targets:
        meta = frappe.get_meta(dt, cached=False)
        fields = [f for f in meta.get("fields") if f.fieldname == "department"]
        if len(fields) > 1:
            _fail("Duplicate department metadata on " + dt)
        field = fields[0] if fields else None
        # Singles store values in tabSingles, not a separate physical table.
        physical = not meta.issingle and not meta.get("is_virtual")
        columns = _columns(dt) if physical else []
        if not field:
            if columns:
                _fail("Orphan department column on " + dt)
            missing.append(dt)
            continue
        if field.fieldtype != "Link" or field.options != "Department":
            _fail("Conflicting department field on " + dt)
        if physical and (
            len(columns) != 1 or columns[0][0] != "varchar"
            or (columns[0][1] or 0) < 140
        ):
            _fail("Department physical column missing or incompatible on " + dt)
    return missing


def _budget_options():
    field = frappe.get_meta("Budget", cached=False).get_field("budget_against")
    if not field:
        _fail("Budget accounting dimension selector missing.")
    return (field.options or "").splitlines()


def _insert_without_deferred_job():
    doc = frappe.get_doc({
        "doctype": "Accounting Dimension",
        **{k: v for k, v in IDENTITY.items() if k != "name"},
        "dimension_defaults": [],
    })
    # Keep validation, naming, insert and other framework hooks. Replace only
    # this new document's standard on_update callback, which otherwise enqueues
    # the dimension DDL after commit. Run the same native generator after insert.
    if type(doc).on_update is not AccountingDimension.on_update:
        _fail("Unexpected Accounting Dimension controller; review required.")
    calls = []

    def defer_native_callback():
        calls.append(True)

    with patch.object(doc, "on_update", defer_native_callback):
        doc.insert(ignore_permissions=True)
    if len(calls) != 1 or doc.name != "Department":
        _fail("Unexpected Accounting Dimension insert lifecycle; preserve state.")
    return doc


def execute():
    targets = sorted(set(get_doctypes_with_dimensions()))
    if not REQUIRED.issubset(targets) or "Budget" not in targets:
        _fail("ERPNext accounting dimension target list is incomplete.")
    doc = _existing_dimension()
    missing = _missing_fields(targets)
    budget_count = _budget_options().count("Department")
    if budget_count != (0 if "Budget" in missing else 1):
        _fail("Inconsistent Budget Department selector; review required.")
    if doc is None:
        doc = _insert_without_deferred_job()
    if missing:
        make_dimension_in_accounting_doctypes(doc=doc, doclist=missing)
    if _missing_fields(targets):
        _fail("Department dimension fields remain incomplete.")
    if "department" not in get_accounting_dimensions():
        _fail("Department dimension is not active.")
    if _budget_options().count("Department") != 1:
        _fail("Budget Department selector not configured exactly once.")
    if _existing_dimension() is None:
        _fail("Department dimension identity missing after creation.")
