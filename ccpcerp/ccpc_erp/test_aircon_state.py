"""Aircon scheduling and physical_location grouping using synthetic units only."""
from datetime import date
import unittest
from ccpcerp.ccpc_erp import aircon_state as ac


def unit(equipment="AC-01", **changes):
    values=dict(equipment=equipment, company="Synthetic Plant", physical_location="Staff House",
                room="Room 1", department="Nearest Department", first_due="2027-01-10", earliest_completion="2027-01-01",
                interval_count=3, interval_unit="Months", recurrence_mode="Completion Based")
    values.update(changes)
    return ac.initial_state(**values)


class TestAirconState(unittest.TestCase):
    def test_staff_house_uses_administrative_department(self):
        s=unit()
        self.assertEqual(s["department"],"Nearest Department")
        self.assertEqual(s["physical_location"],"Staff House")

    def test_building_and_company_required(self):
        for changes in ({"physical_location":""},{"company":""},{"interval_count":0},{"department":""},{"department":None}):
            with self.assertRaises(ValueError):
                unit(**changes)

    def test_independent_frequencies(self):
        for months, expected in ((1,date(2027,2,12)),(3,date(2027,4,12)),(6,date(2027,7,12))):
            s=unit(interval_count=months)
            evidence, updates=ac.transition(s,expected_sequence=1,expected_revision=1,
                expected_due="2027-01-10",completed_on="2027-01-12",today="2027-01-12")
            self.assertEqual(updates["next_due"],expected)
            self.assertEqual(evidence["completed_on"],date(2027,1,12))
            self.assertEqual(s["next_due"],date(2027,1,10))

    def test_fixed_calendar(self):
        s=unit(recurrence_mode="Fixed Anchor")
        _, u=ac.transition(s,expected_sequence=1,expected_revision=1,
            expected_due="2027-01-10",completed_on="2027-01-12",today="2027-01-12")
        self.assertEqual(u["next_due"],date(2027,4,10))

    def test_stale_completion_rejected(self):
        s=unit()
        _,u=ac.transition(s,expected_sequence=1,expected_revision=1,
            expected_due="2027-01-10",completed_on="2027-01-12",today="2027-01-12")
        with self.assertRaises(ValueError):
            ac.transition(dict(s,**u),expected_sequence=1,expected_revision=1,
                expected_due="2027-01-10",completed_on="2027-01-12",today="2027-01-12")

    def test_groups_by_building_across_departments(self):
        rows=[unit("AC-01"),unit("AC-02",physical_location="Admin",room="Office"),
              unit("AC-03",room="Room 2",first_due="2027-02-01"),
              unit("AC-05",department="Other Department"),
              dict(unit("AC-04"),status="Inactive")]
        result=ac.due_groups(rows,company="Synthetic Plant",through="2027-01-15",
                             locations=["Admin","Staff House"])
        self.assertEqual([(b,[r["equipment"] for r in group]) for b,group in result],
                         [("Admin",["AC-02"]),("Staff House",["AC-01","AC-05"])])
        self.assertEqual(len(ac.due_groups(rows,company="Synthetic Plant",through="2027-01-15",
                        locations=["Admin","Staff House"],room="Room 1")),1)

    def test_reject_cross_company_building_and_duplicate(self):
        s=unit()
        for rows, locations in (([s],["Admin"]),([s, s],["Staff House"]),
                                ([unit(company="Other Plant")],["Staff House"])):
            with self.assertRaises(ValueError):
                ac.due_groups(rows,company="Synthetic Plant",through="2027-01-15",locations=locations)

    def test_completion_leaves_other_due_units(self):
        s=unit()
        _,u=ac.transition(s,expected_sequence=1,expected_revision=1,
            expected_due="2027-01-10",completed_on="2027-01-12",today="2027-01-12")
        result=ac.due_groups([dict(s,**u),unit("AC-02")],company="Synthetic Plant",
                             through="2027-01-15",locations=["Staff House"])
        self.assertEqual([r["equipment"] for r in result[0][1]],["AC-02"])


    def test_registry_location_is_authoritative(self):
        registry = dict(name="AC-99", equipment_number="AC-99", company="Synthetic Plant",
                        department="Nearest Department", physical_location="Staff House", status="Active")
        args = dict(first_due="2027-01-10", earliest_completion="2027-01-01",
                    interval_count=3, interval_unit="Months", recurrence_mode="Completion Based")
        s = ac.registry_state(registry, **args)
        self.assertEqual(s["physical_location"], "Staff House")
        self.assertEqual(s["equipment"], "AC-99")
        self.assertIsNone(s["room"])
        for changes in ({"physical_location":""},{"physical_location":None},
                        {"status":"Inactive"},{"equipment_number":"AC-98"}):
            with self.assertRaises(ValueError):
                ac.registry_state(dict(registry, **changes), **args)

    def test_no_implicit_location_alias_or_cross_scope(self):
        rows = [unit(physical_location="Staffhouse")]
        with self.assertRaises(ValueError):
            ac.due_groups(rows, company="Synthetic Plant", through="2027-01-15",
                          locations=["Staff House"])


    def test_selection_exact_aircon_id_and_actual_date(self):
        row = dict(schedule=ac.schedule_key("AC-01"), sequence=1, revision=1,
                   due="2027-01-10", completed_on="2027-01-12")
        self.assertEqual(ac.validate_selection([row])[0]["completed_on"], date(2027,1,12))
        for rows in ([], [row,row], [dict(row,schedule="PM-S-"+"a"*64)],
                     [dict(row,recorded_by="other")], [dict(row,physical_location="other")],
                     [dict(row,quantity=10)], [dict(row,completed_on="")]):
            with self.assertRaises(ValueError):
                ac.validate_selection(rows)

    def test_no_future_completion(self):
        s = unit()
        with self.assertRaises(ValueError):
            ac.transition(s,expected_sequence=1,expected_revision=1,expected_due="2027-01-10",
                          completed_on="2027-01-13",today="2027-01-12")
