"""Source contracts for native assignment extension; native integration pending."""
import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).parent


class TestAssignmentContract(unittest.TestCase):
    def test_shared_ledger_preserves_legacy_links_and_permissions(self):
        folder=ROOT/"doctype"/"equipment_asset_assignment"
        doc=json.loads((folder/"equipment_asset_assignment.json").read_text())
        fields={f["fieldname"]:f for f in doc["fields"]}
        self.assertEqual(doc["name"],"Equipment Asset Assignment")
        self.assertEqual(doc["autoname"],"EAA-.#####")
        self.assertEqual(fields["asset"]["options"],"Asset")
        self.assertFalse(fields["asset"].get("reqd"))
        self.assertEqual(fields["operational_asset"]["options"],"CCPC Operational Asset")
        self.assertEqual(fields["operational_asset"]["search_index"],1)
        self.assertEqual({p["role"] for p in doc["permissions"]},{"System Manager"})
        for field in ("operational_asset","component_position","component_position_key"):
            self.assertEqual(fields[field]["read_only"],1)
            self.assertEqual(fields[field]["no_copy"],1)
        self.assertEqual(doc["field_order"],list(fields))

    def test_native_controller_protects_operational_history(self):
        p=ROOT/"doctype"/"equipment_asset_assignment"/"equipment_asset_assignment.py"
        source=p.read_text()
        cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef))
        methods={n.name:ast.unparse(n) for n in cls.body if isinstance(n,ast.FunctionDef)}
        self.assertIn("validate_operational_assignment",methods["validate"])
        self.assertIn("self.validate_overlap",methods["validate"])
        self.assertIn("OPERATIONAL_TOKEN",methods["validate_operational_assignment"])
        self.assertIn("validate_immutability",methods["validate_operational_assignment"])
        self.assertIn("operational_asset",methods["on_trash"])
        for field in ("operational_asset","component_position","component_position_key"):
            self.assertIn(field,source)

    def test_private_service_no_commit_or_public_endpoint(self):
        source=(ROOT/"operational_assignment_service.py").read_text()
        ast.parse(source)
        self.assertNotIn("@frappe.whitelist",source)
        self.assertNotIn("frappe.db.commit(",source)
        self.assertIn("ccpc_operational_asset_review_enabled",source)
        self.assertIn("ccpc_operational_asset_review_scopes",source)
        self.assertIn("save_point=marker",source)
        self.assertIn("FOR UPDATE",source)
        self.assertIn("occupancy.movement_selection",source)
        self.assertIn("occupancy.validate_assignment",source)
        self.assertIn("native_permission",source)

    def test_legacy_snapshot_does_not_select_new_component(self):
        source=(ROOT/"equipment_asset.py").read_text()
        tree=ast.parse(source)
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef)
                and n.name=="get_current_equipment_asset")
        self.assertIn("if assignment.get('operational_asset'):\n            continue",ast.unparse(fn))
