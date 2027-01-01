"""Source-level schema contract; not a native Frappe migration test."""
import ast
import json
from pathlib import Path
import unittest

from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES, MODES, UNITS

ROOT = Path(__file__).parent / "doctype"


class TestPMSchema(unittest.TestCase):
    def load(self, slug):
        doc = json.loads((ROOT / slug / (slug + ".json")).read_text())
        fields = {f["fieldname"]: f for f in doc["fields"]}
        self.assertEqual(len(fields), len(doc["fields"]))
        self.assertEqual(doc["field_order"], list(fields))
        return doc, fields

    def test_protected_schema(self):
        for slug, key in (("ccpc_pm_schedule", "schedule_key"),
                          ("ccpc_pm_occurrence", "occurrence_key")):
            with self.subTest(slug=slug):
                doc, fields = self.load(slug)
                self.assertEqual(doc["autoname"], "field:" + key)
                self.assertEqual(doc["engine"], "InnoDB")
                self.assertEqual(doc["permissions"], [])
                self.assertEqual(doc["allow_rename"], 0)
                self.assertEqual(doc["track_changes"], 1)
                self.assertEqual(fields[key]["unique"], 1)
                self.assertEqual(fields[key]["reqd"], 1)
                self.assertTrue(all(f["read_only"] and f["no_copy"] for f in fields.values()))
                for field, options in (("category", CATEGORIES), ("recurrence_mode", MODES),
                                       ("interval_unit", UNITS)):
                    self.assertEqual(fields[field]["options"].splitlines(), list(options))
                for field, target in (("equipment", "Equipment Registry"), ("company", "Company"),
                                      ("department", "Department")):
                    self.assertEqual(fields[field]["options"], target)
                    self.assertEqual(fields[field]["reqd"], 1)
                self.assertEqual(fields["planned_quantity_recorded"]["fieldtype"], "Check")

    def test_completion_evidence(self):
        _, schedule = self.load("ccpc_pm_schedule")
        _, history = self.load("ccpc_pm_occurrence")
        self.assertEqual(history["schedule"]["options"], "CCPC PM Schedule")
        for name in ("first_due", "next_due", "earliest_completion",
                     "occurrence_sequence", "recurrence_cycle", "revision"):
            self.assertEqual(schedule[name]["reqd"], 1)
        for name in ("original_due", "completed_on", "next_due_at_completion",
                     "schedule_revision", "occurrence_sequence", "performed_by",
                     "recorded_by", "recorded_at"):
            self.assertEqual(history[name]["reqd"], 1)
        self.assertEqual(history["actual_quantity_recorded"]["fieldtype"], "Check")
        self.assertEqual(history["paper_reference"]["reqd"], 0)
        self.assertFalse(any("verified" in k or "approved_by" in k for k in history))

    def test_private_service_controller_guard(self):
        for slug, name in (("ccpc_pm_schedule", "CCPCPMSchedule"),
                           ("ccpc_pm_occurrence", "CCPCPMOccurrence")):
            tree = ast.parse((ROOT / slug / (slug + ".py")).read_text())
            controller = next(n for n in tree.body if isinstance(n, ast.ClassDef))
            self.assertEqual(controller.name, name)
            methods = {n.name: n for n in controller.body if isinstance(n, ast.FunctionDef)}
            for hook in ("before_insert", "validate"):
                self.assertEqual(ast.unparse(methods[hook].body[0]), "require_service(self, frappe)")
            self.assertEqual(ast.unparse(methods["on_trash"].body[0]), "forbid_delete(frappe)")
            self.assertIn("frappe.PermissionError", ast.unparse(methods["before_rename"]))
            if slug == "ccpc_pm_occurrence":
                self.assertIn("not self.is_new()", ast.unparse(methods["validate"]))


    def test_equipment_history_layout(self):
        doc = json.loads((ROOT / "equipment_registry" / "equipment_registry.json").read_text())
        fields = {f["fieldname"]: f for f in doc["fields"]}
        self.assertEqual(doc["field_order"][-4:], [
            "job_order_history_section", "job_order_history_view",
            "lubrication_history_section", "lubrication_history_view"])
        for field in ("job_order_history_view", "lubrication_history_view"):
            self.assertEqual(fields[field]["fieldtype"], "HTML")
        self.assertEqual(fields["lubrication_history_section"]["collapsible"], 1)
        # Existing permissions and master fields are not extended by the history views.
        self.assertEqual({p["role"] for p in doc["permissions"]},
                         {"System Manager", "Maintenance Supervisor", "Stockroom Personnel"})


    def test_equipment_pm_identity_guards(self):
        tree = ast.parse((ROOT / "equipment_registry" / "equipment_registry.py").read_text())
        controller = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        methods = {n.name: n for n in controller.body if isinstance(n, ast.FunctionDef)}
        for hook in ("validate", "before_rename", "on_trash"):
            self.assertIn("has_protected_pm_records", ast.unparse(methods[hook]))
        guard = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                     and n.name == "has_protected_pm_records")
        source = ast.unparse(guard)
        for value in ("FOR UPDATE", "cached=False", "CCPC PM Schedule", "CCPC PM Occurrence"):
            self.assertIn(value, source)
