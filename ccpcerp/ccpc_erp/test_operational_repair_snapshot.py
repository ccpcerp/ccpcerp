"""Pure repair snapshot and source schema contracts."""
import json
from pathlib import Path
import unittest
from ccpcerp.ccpc_erp import operational_repair_snapshot as s

ROOT = Path(__file__).parent

def evidence(**changes):
    args=dict(selection="EAA-00001",equipment="BELT-1",company="Plant",department="Area A",
              position=dict(name="BELT-1",equipment_number="BELT-1",company="Plant",
                            department="Area A",status="Active"),
              assignment=dict(name="EAA-00001",equipment="BELT-1",company="Plant",
                operational_asset="MOTOR-1",asset=None,component_position="Drive Motor 1",
                component_position_key="drive motor 1",installed_on="2027-01-01 08:00:00",
                removed_on=None),
              unit=dict(name="MOTOR-1",asset_id="MOTOR-1",company="Plant",native_asset=None),
              as_of="2027-01-02 10:00:00")
    args.update(changes)
    return args

class TestRepairSnapshot(unittest.TestCase):
    def test_explicit_selection_without_financial_asset(self):
        self.assertEqual(s.selected_snapshot(**evidence()),dict(
            affected_component_assignment="EAA-00001",operational_asset="MOTOR-1",
            component_position="Drive Motor 1"))

    def test_wrong_equipment_department_company_or_assignment(self):
        for change in ({"equipment":"BELT-2"},{"company":"Other"},{"department":"Other"},
                       {"selection":"EAA-00002"}):
            with self.assertRaises(ValueError):
                s.selected_snapshot(**evidence(**change))

    def test_removed_future_or_wrong_identity(self):
        args=evidence()
        for change in ({"removed_on":"2027-01-02 09:00:00"},{"installed_on":"2027-01-03 00:00:00"},
                       {"operational_asset":"MOTOR-2"},{"asset":"FA-1"},{"component_position_key":"incorrect"}):
            with self.assertRaises(ValueError):
                s.selected_snapshot(**evidence(assignment=dict(args["assignment"],**change)))

    def test_historical_copy_after_transfer(self):
        original=s.selected_snapshot(**evidence())
        # No current assignment lookup is needed when copying old evidence.
        self.assertEqual(s.historical_snapshot(original),original)
        with self.assertRaises(ValueError):
            s.historical_snapshot(dict(original,operational_asset=None))

    def test_immutable_context_and_legacy_blanks(self):
        old=dict(s.selected_snapshot(**evidence()),equipment="BELT-1",company="Plant",department="Area A")
        s.assert_immutable(old,dict(old))
        for change in ({"operational_asset":"MOTOR-2"},{"equipment":"BELT-2"},
                       {"company":"Other"},{"department":"Other"},{"affected_component_assignment":None}):
            with self.assertRaises(ValueError):
                s.assert_immutable(old,dict(old,**change))
        s.assert_immutable({},dict(equipment="BELT-2",operational_asset=""))
        with self.assertRaises(ValueError):
            s.assert_immutable({},old)

    def test_both_forms_have_optional_independent_snapshot_fields(self):
        for kind in ("work_request","job_order"):
            doc=json.loads((ROOT/"doctype"/kind/(kind+".json")).read_text())
            fields={f["fieldname"]:f for f in doc["fields"]}
            self.assertEqual(fields["asset"]["options"],"Asset")
            self.assertEqual(fields["affected_component_assignment"]["options"],"Equipment Asset Assignment")
            self.assertFalse(fields["affected_component_assignment"].get("reqd"))
            self.assertEqual(fields["operational_asset"]["options"],"CCPC Operational Asset")
            self.assertEqual(fields["operational_asset"]["read_only"],1)
            self.assertEqual(fields["component_position"]["read_only"],1)
            source=(ROOT/"doctype"/kind/(kind+".py")).read_text()
            self.assertIn("validate_snapshot_immutable",source)
            self.assertIn("affected_component_assignment",source)
