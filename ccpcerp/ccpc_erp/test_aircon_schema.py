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
            self.assertEqual(fields["operational_asset"]["options"],"CCPC Operational Asset")
            self.assertEqual(fields["operational_asset"]["reqd"],1)
            self.assertEqual(doc["field_order"],list(fields))
            self.assertNotIn("lubricant",fields)
            self.assertNotIn("planned_quantity",fields)
            self.assertTrue(all(f["read_only"] and f["no_copy"] for f in fields.values()))
            if kind=="schedule":
                self.assertEqual(fields["operational_asset"]["unique"],1)
                for name in ("equipment","department","section","physical_location","room"):
                    self.assertNotIn(name,fields)
            else:
                self.assertEqual(fields["schedule"]["options"],"CCPC Aircon Schedule")
                self.assertEqual(fields["equipment_asset_assignment"]["options"],"Equipment Asset Assignment")
                self.assertEqual(fields["physical_location"]["reqd"],1)
                self.assertEqual(fields["department"]["reqd"],1)
                self.assertEqual(fields["equipment"]["options"],"Equipment Registry")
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
        self.assertTrue(any(isinstance(n,ast.FunctionDef) and n.name=="due_worklist" for n in tree.body))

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


    def test_room_is_optional_installation_field(self):
        doc=json.loads((ROOT/"doctype"/"equipment_registry"/"equipment_registry.json").read_text())
        fields={f["fieldname"]:f for f in doc["fields"]}
        self.assertEqual(fields["aircon_room"]["fieldtype"],"Data")
        self.assertFalse(fields["aircon_room"].get("reqd"))
        source=(ROOT/"doctype"/"equipment_registry"/"equipment_registry.py").read_text()
        self.assertIn('"physical_location", "aircon_room"',source)
        service=(ROOT/"aircon_service.py").read_text()
        self.assertIn('room=context["room"]',service)
        self.assertIn("def combined_worklist(",service)


    def test_aircon_review_api_and_role_boundary(self):
        source=(ROOT/"aircon_api.py").read_text()
        tree=ast.parse(source)
        functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        endpoints={"list_scopes","get_worklist","print_worklist","save_completions","setup_schedule","list_setup_candidates"}
        self.assertEqual({name for name,n in functions.items() if n.decorator_list},endpoints)
        for name in endpoints:
            self.assertEqual([ast.unparse(d) for d in functions[name].decorator_list],
                             ["frappe.whitelist(methods=['POST'])"])
        self.assertIn("ccpc_aircon_ui_review_scopes",source)
        self.assertNotIn("ignore_permissions=True",source)
        self.assertNotIn("frappe.db.commit(",source)
        self.assertIn("_locations(company, [physical_location])",ast.unparse(functions["_save"]))
        role=(ROOT/"aircon_roles.py").read_text()
        self.assertIn('doctype="Role"',role)
        self.assertNotIn("Has Role",role)
        hooks=(ROOT.parent/"hooks.py").read_text()
        self.assertIn("aircon_roles.ensure_aircon_role",hooks)
        doc=json.loads((ROOT/"doctype"/"equipment_registry"/"equipment_registry.json").read_text())
        self.assertNotIn("Aircon Maintenance Personnel",{p["role"] for p in doc["permissions"]})


    def test_supervisor_inherits_both_completion_services(self):
        for module in ("aircon_service.py","pm_service.py"):
            tree=ast.parse((ROOT/module).read_text())
            functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
            completion=ast.unparse(functions["complete_selected"])
            self.assertIn("_authority((PLANNER, PERFORMER),",completion)
            self.assertIn("_authority(PLANNER,",ast.unparse(functions["create_schedule"]))
            self.assertIn("set(allowed_roles)",ast.unparse(functions["_authority"]))


    def test_aircon_desk_page_scope(self):
        folder=ROOT/"page"/"ccpc_aircon"
        doc=json.loads((folder/"ccpc_aircon.json").read_text())
        self.assertEqual(doc["name"],"ccpc-aircon")
        self.assertEqual({r["role"] for r in doc["roles"]},
            {"Maintenance Supervisor","Aircon Maintenance Personnel"})
        source=(folder/"ccpc_aircon.js").read_text()
        self.assertIn('type:"POST"',source)
        self.assertNotIn("frappe.client.",source)
        self.assertIn("list_setup_candidates",source)
