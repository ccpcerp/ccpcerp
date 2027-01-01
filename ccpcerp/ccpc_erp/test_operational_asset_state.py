"""Synthetic operational identity contracts; no native database claims."""
import json
from pathlib import Path
import unittest

from ccpcerp.ccpc_erp import operational_asset_state as state
from ccpcerp.ccpc_erp import aircon_asset_state as aircon


class TestOperationalAsset(unittest.TestCase):
    def setUp(self):
        self.input = dict(asset_id="UNIT-001", company="Synthetic Plant", equipment_type="Aircon")

    def test_old_unit_without_financial_or_serial_data(self):
        unit = state.identity(self.input)
        self.assertIsNone(unit["serial_number"])
        self.assertIsNone(unit["manufacturer"])
        self.assertIsNone(unit["model"])
        self.assertIsNone(unit["native_asset"])
        state.check_native_reference(unit, None)

    def test_identity_and_unknown_fields(self):
        for change in ({"asset_id":""}, {"company":None}, {"equipment_type":""},
                       {"acquisition_cost":0}, {"gross_purchase_amount":1},
                       {"depreciation":0}, {"installed_location":"Office"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                state.identity(dict(self.input, **change))

    def test_optional_native_reference_is_not_an_accounting_creation(self):
        unit = state.identity(dict(self.input, native_asset="FA-001"))
        valid = dict(name="FA-001", company="Synthetic Plant", docstatus=1, status="Submitted")
        state.check_native_reference(unit, valid)
        for ref in (None, dict(valid, company="Other Plant"), dict(valid, docstatus=0),
                    dict(valid, name="FA-002"), dict(valid, status="Scrapped")):
            with self.assertRaises(ValueError):
                state.check_native_reference(unit, ref)
        with self.assertRaises(ValueError):
            state.check_native_reference(state.identity(self.input), valid)

    def test_cleaning_identity_requires_no_native_asset(self):
        unit = state.identity(self.input)
        s = aircon.initial_state(operational_asset=unit["asset_id"], company=unit["company"],
            first_due="2027-01-10", earliest_completion="2027-01-01",
            interval_count=3, interval_unit="Months", recurrence_mode="Completion Based")
        self.assertEqual(s["operational_asset"],"UNIT-001")
        self.assertNotIn("native_asset", s)
        self.assertNotIn("asset", s)

    def test_master_schema_contract(self):
        path = Path(__file__).parent / "doctype" / "ccpc_operational_asset" / "ccpc_operational_asset.json"
        doc = json.loads(path.read_text())
        fields = {f["fieldname"]:f for f in doc["fields"]}
        self.assertEqual({k for k,v in fields.items() if v.get("reqd")},state.REQUIRED)
        self.assertEqual(set(fields),state.REQUIRED | state.OPTIONAL)
        self.assertEqual(doc["autoname"],"field:asset_id")
        self.assertEqual(doc["permissions"],[])
        self.assertEqual(doc["allow_rename"],0)
        self.assertEqual(fields["native_asset"]["options"],"Asset")
        self.assertEqual(fields["native_asset"]["unique"],1)
        self.assertEqual(fields["asset_id"]["unique"],1)
