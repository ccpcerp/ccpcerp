"""Static schema/controller contracts; no claim of native DB acceptance."""
import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).parent


class TestAirconSchema(unittest.TestCase):
    def test_independent_protected_schema(self):
        for kind, key in (("schedule","schedule_key"),("occurrence","occurrence_key")):
            slug = "ccpc_aircon_" + kind
            folder = ROOT / "doctype" / slug
            doc = json.loads((folder / (slug+".json")).read_text())
            fields = {f["fieldname"]: f for f in doc["fields"]}
            self.assertEqual(doc["permissions"], [])
            self.assertEqual(doc["engine"], "InnoDB")
            self.assertEqual(doc["autoname"], "field:"+key)
            self.assertEqual(doc["allow_rename"], 0)
            self.assertEqual(fields[key]["unique"],1)
            self.assertEqual(fields["physical_location"]["reqd"],1)
            self.assertEqual(fields["department"]["reqd"],1)
            self.assertEqual(fields["equipment"]["options"],"Equipment Registry")
            self.assertEqual(doc["field_order"],list(fields))
            self.assertNotIn("lubricant",fields)
            self.assertNotIn("planned_quantity",fields)
            self.assertTrue(all(f["read_only"] and f["no_copy"] for f in fields.values()))
            if kind=="schedule":
                self.assertEqual(fields["equipment"]["unique"],1)
            else:
                self.assertEqual(fields["schedule"]["options"],"CCPC Aircon Schedule")
            controller=(folder / (slug+".py")).read_text()
            ast.parse(controller)
            self.assertIn("require_service(self)",controller)
            self.assertIn("def on_trash(",controller)
            self.assertIn("def before_rename(",controller)
            if kind=="occurrence":
                self.assertIn("if not self.is_new()",controller)

    def test_private_service_contract(self):
        source=(ROOT / "aircon_service.py").read_text()
        tree=ast.parse(source)
        self.assertNotIn("@frappe.whitelist",source)
        self.assertNotIn("frappe.db.commit(",source)
        self.assertIn("ccpc_aircon_review_enabled",source)
        self.assertIn("ccpc_aircon_review_scopes",source)
        self.assertIn("FOR UPDATE",source)
        self.assertIn("save_point=marker",source)
        self.assertIn("ac.validate_selection(rows)",source)
        self.assertTrue(any(isinstance(n,ast.FunctionDef) and n.name=="complete_selected" for n in tree.body))

    def test_registry_location_guard_only_for_aircon_records(self):
        source=(ROOT / "doctype" / "equipment_registry" / "equipment_registry.py").read_text()
        tree=ast.parse(source)
        controller=next(n for n in tree.body if isinstance(n,ast.ClassDef))
        methods={n.name:ast.unparse(n) for n in controller.body if isinstance(n,ast.FunctionDef)}
        for name in ("validate","before_rename","on_trash"):
            self.assertIn("has_protected_aircon_records",methods[name])
        self.assertIn("physical_location",methods["validate"])
        self.assertIn("has_protected_pm_records",methods["validate"])
        self.assertIn("validate_department_company",methods["validate"])
