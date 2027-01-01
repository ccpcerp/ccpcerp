"""Synthetic multi-component assignment tests."""
import unittest
from ccpcerp.ccpc_erp.operational_assignment_state import validate_assignment, movement_selection

NOW = "2027-01-20 12:00:00"

def row(unit="MOTOR-1", slot="Drive motor", equipment="BELT-1", **kw):
    return dict(dict(name="ASSIGN-"+unit, operational_asset=unit, asset=None,
                component_position=slot, equipment=equipment, company="Plant",
                installed_on="2027-01-01 00:00:00", removed_on=None), **kw)

def check(candidate, existing):
    return validate_assignment(candidate, existing,
        equipment=dict(name=candidate["equipment"], company="Plant", status="Active"),
        unit=dict(asset_id=candidate["operational_asset"], company="Plant",
                  native_asset=candidate["asset"]), as_of=NOW)

class TestOperationalAssignment(unittest.TestCase):
    def test_many_components_on_one_equipment(self):
        rows=[row("MOTOR-"+str(i), "Motor "+str(i)) for i in range(1,25)]
        accepted=[]
        for item in rows:
            check(item,accepted)
            accepted.append(item)
        check(row("PUMP-1","Oil pump"), accepted)

    def test_duplicate_physical_unit_across_equipment(self):
        with self.assertRaisesRegex(ValueError,"Physical asset"):
            check(row(equipment="BELT-2"),[row()])

    def test_same_component_position_cannot_overlap(self):
        with self.assertRaisesRegex(ValueError,"Component position"):
            check(row("MOTOR-2","DRIVE  MOTOR"),[row()])

    def test_replacement_at_removal_boundary(self):
        old=row(removed_on="2027-01-10 08:00:00")
        replacement=row("MOTOR-2",installed_on="2027-01-10 08:00:00")
        check(replacement,[old,row("PUMP-1","Oil pump")])
        check(row(equipment="BELT-2",installed_on="2027-01-10 08:00:00"),[old])

    def test_native_alias_not_duplicate_physical_unit(self):
        old=row(operational_asset=None, component_position=None, asset="FA-1")
        with self.assertRaisesRegex(ValueError,"Physical asset"):
            check(row("MOTOR-2",equipment="BELT-2",asset="FA-1"),[old])

    def test_legacy_whole_position_requires_reconciliation(self):
        legacy=row(operational_asset=None, component_position=None, asset="FA-1")
        with self.assertRaisesRegex(ValueError,"legacy mapping"):
            check(row("PUMP-1","Oil pump"),[legacy])

    def test_wrong_company_missing_slot_or_future_removal(self):
        for candidate in (row(company="Other"),row(slot=""),
                          row(removed_on="2027-02-01 00:00:00")):
            with self.assertRaises(ValueError):
                check(candidate,[])


    def test_movement_swap_selection_and_sort(self):
        install = [dict(equipment="BELT-2", operational_asset="MOTOR-1", component_position="Drive motor"),
                   dict(equipment="BELT-1", operational_asset="MOTOR-2", component_position="Drive motor")]
        closed, selected, reason = movement_selection(["A-2","A-1"], install, "Swap motors")
        self.assertEqual(closed, ["A-1","A-2"])
        self.assertEqual([r["equipment"] for r in selected], ["BELT-1","BELT-2"])
        self.assertEqual(reason, "Swap motors")

    def test_movement_refuses_duplicate_or_unapproved_fields(self):
        row1 = dict(equipment="BELT-1", operational_asset="MOTOR-1", component_position="Drive motor")
        for close, install in (([],[]),(["A-1","A-1"],[]),([], [row1,row1]),
                ([],[row1,dict(row1,operational_asset="MOTOR-2",component_position="DRIVE MOTOR")]),
                ([],[dict(row1,company="Other")]),([], [dict(row1,installed_on=NOW)]),
                (["A-"+str(i) for i in range(51)], [])):
            with self.assertRaises(ValueError):
                movement_selection(close, install, "Test movement")
