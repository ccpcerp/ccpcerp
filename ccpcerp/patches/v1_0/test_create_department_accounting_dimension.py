"""Pure regression tests; no site or database access."""
from unittest import TestCase
from unittest.mock import patch

import frappe

from ccpcerp.patches.v1_0 import create_department_accounting_dimension as migration


class TestDepartmentDimension(TestCase):
    def setUp(self):
        failure = patch.object(migration, "_fail", side_effect=ValueError("guard"))
        failure.start()
        self.addCleanup(failure.stop)

    def test_existing_dimension_is_not_recreated(self):
        doc = object()
        targets = sorted(migration.REQUIRED | {"Budget"})
        with (
            patch.object(migration, "get_doctypes_with_dimensions", return_value=targets),
            patch.object(migration, "_existing_dimension", return_value=doc),
            patch.object(migration, "_missing_fields", return_value=[]),
            patch.object(migration, "_budget_options", return_value=["Department"]),
            patch.object(migration, "get_accounting_dimensions", return_value=["department"]),
            patch.object(migration, "_insert_without_deferred_job") as insert,
            patch.object(migration, "make_dimension_in_accounting_doctypes") as generate,
        ):
            migration.execute()
            migration.execute()
            insert.assert_not_called()
            generate.assert_not_called()

    def test_create_generates_only_missing_fields(self):
        doc = object()
        targets = sorted(migration.REQUIRED | {"Budget"})
        with (
            patch.object(migration, "get_doctypes_with_dimensions", return_value=targets),
            patch.object(migration, "_existing_dimension", side_effect=[None, doc]),
            patch.object(migration, "_missing_fields", side_effect=[targets, []]),
            patch.object(migration, "_budget_options", side_effect=[[], ["Department"]]),
            patch.object(migration, "get_accounting_dimensions", return_value=["department"]),
            patch.object(migration, "_insert_without_deferred_job", return_value=doc),
            patch.object(migration, "make_dimension_in_accounting_doctypes") as generate,
        ):
            migration.execute()
            generate.assert_called_once_with(doc=doc, doclist=targets)

    def test_conflicting_budget_prevents_writes(self):
        with (
            patch.object(migration, "get_doctypes_with_dimensions",
                         return_value=list(migration.REQUIRED | {"Budget"})),
            patch.object(migration, "_existing_dimension", return_value=None),
            patch.object(migration, "_missing_fields", return_value=["Budget"]),
            patch.object(migration, "_budget_options", return_value=["Department"]),
            patch.object(migration, "_insert_without_deferred_job") as insert,
        ):
            with self.assertRaises(ValueError):
                migration.execute()
            insert.assert_not_called()

    def test_missing_physical_column_rejected(self):
        field = frappe._dict(fieldname="department", fieldtype="Link", options="Department")
        meta = frappe._dict(fields=[field], issingle=0, is_virtual=0)
        with (
            patch.object(frappe, "get_meta", return_value=meta),
            patch.object(migration, "_columns", return_value=[]),
        ):
            with self.assertRaises(ValueError):
                migration._missing_fields(["Stock Entry Detail"])

    def test_orphan_column_rejected(self):
        meta = frappe._dict(fields=[], issingle=0, is_virtual=0)
        with (
            patch.object(frappe, "get_meta", return_value=meta),
            patch.object(migration, "_columns", return_value=[("varchar", 140)]),
        ):
            with self.assertRaises(ValueError):
                migration._missing_fields(["Stock Entry Detail"])

    def test_valid_existing_column_preserved(self):
        field = frappe._dict(fieldname="department", fieldtype="Link", options="Department")
        meta = frappe._dict(fields=[field], issingle=0, is_virtual=0)
        with (
            patch.object(frappe, "get_meta", return_value=meta),
            patch.object(migration, "_columns", return_value=[("varchar", 140)]),
        ):
            self.assertEqual(migration._missing_fields(["Stock Entry Detail"]), [])

    def test_native_on_update_is_deferred_on_new_document_only(self):
        class Doc:
            name = "Department"

            def on_update(self):
                raise AssertionError("Deferred queue job must not run")

            def insert(self, **kwargs):
                self.on_update()

        doc = Doc()
        with (
            patch.object(migration, "AccountingDimension", Doc),
            patch.object(frappe, "get_doc", return_value=doc),
        ):
            self.assertIs(migration._insert_without_deferred_job(), doc)
        with self.assertRaises(AssertionError):
            doc.on_update()
