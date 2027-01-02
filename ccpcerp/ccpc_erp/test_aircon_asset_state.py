"""Pure synthetic Operational Asset assignment and cleaning identity tests."""
from datetime import date
import unittest

from ccpcerp.ccpc_erp import aircon_asset_state as ac
from ccpcerp.ccpc_erp.aircon_state import schedule_key as old_key


def schedule(operational_asset="UNIT-001", **kw):
    values=dict(operational_asset=operational_asset,company="Synthetic Plant",first_due="2027-01-10",
                earliest_completion="2027-01-01",interval_count=3,
                interval_unit="Months",recurrence_mode="Completion Based")
    values.update(kw)
    return ac.initial_state(**values)


def assignment(operational_asset="UNIT-001",equipment="AC-001",name="ASSIGN-001",**kw):
    return dict(dict(operational_asset=operational_asset,equipment=equipment,name=name,company="Synthetic Plant",
                     installed_on="2026-12-01 09:00:00",removed_on=None),**kw)


def position(equipment="AC-001",**kw):
    return dict(dict(name=equipment,equipment_number=equipment,company="Synthetic Plant",
                     department="Admin",physical_location="Office",status="Active"),**kw)


def finish(s, a, p, **kw):
    args=dict(expected_assignment=a["name"],expected_equipment=p["name"],
              expected_sequence=s["occurrence_sequence"],expected_revision=s["revision"],
              expected_due=s["next_due"],completed_on="2027-01-12",
              as_of="2027-01-12 12:00:00")
    args.update(kw)
    return ac.complete(s,a,p,**args)


class TestAssetAircon(unittest.TestCase):
    def test_unit_key_separate_from_old_position_key(self):
        self.assertNotEqual(ac.schedule_key("AC-001"),old_key("AC-001"))
        self.assertNotEqual(ac.schedule_key("UNIT-001"),ac.schedule_key("UNIT-002"))

    def test_schedule_follows_asset_after_swap(self):
        s=schedule()
        event, updates=finish(s,assignment(),position())
        updated=dict(s,**updates)
        dest=position("AC-002",physical_location="Staff House")
        new_assignment=assignment(equipment="AC-002",name="ASSIGN-002",
                                  installed_on="2027-01-13 08:00:00")
        row=ac.worklist_row(updated,new_assignment,dest,as_of="2027-01-14 10:00:00")
        self.assertEqual(row["schedule_key"],s["schedule_key"])
        self.assertEqual(row["next_due"],date(2027,4,12))
        self.assertEqual(row["physical_location"],"Staff House")
        self.assertEqual(event["equipment"],"AC-001")
        self.assertEqual(event["physical_location"],"Office")

    def test_replacement_has_own_due_date(self):
        old=schedule()
        replacement=schedule("UNIT-002",first_due="2027-02-10")
        row=ac.worklist_row(replacement,assignment(operational_asset="UNIT-002",name="ASSIGN-002"),position(),
                           as_of="2027-01-12 12:00:00")
        self.assertNotEqual(old["schedule_key"],row["schedule_key"])
        self.assertEqual(row["next_due"],date(2027,2,10))

    def test_stale_report_and_return_to_same_position(self):
        s=schedule()
        for a,p in ((assignment(equipment="AC-002",name="ASSIGN-002"),position("AC-002")),
                    (assignment(name="ASSIGN-003"),position())):
            with self.assertRaises(ValueError):
                finish(s,a,p,expected_assignment="ASSIGN-001",expected_equipment="AC-001")

    def test_wrong_unit_cross_company_or_closed_assignment(self):
        s=schedule()
        for a,p in ((assignment(operational_asset="UNIT-002"),position()),
                    (assignment(company="Other Plant"),position()),
                    (assignment(),position(company="Other Plant")),
                    (assignment(removed_on="2027-01-10 10:00:00"),position()),
                    (assignment(installed_on="2027-01-13 00:00:00"),position()),
                    (assignment(),position(status="Inactive")),
                    (assignment(),position(physical_location=""))):
            with self.assertRaises(ValueError):
                ac.worklist_row(s,a,p,as_of="2027-01-12 12:00:00")

    def test_ambiguous_swap_date_requires_review(self):
        s=schedule()
        for dt in ("2027-01-12 08:00:00","2027-01-13 00:00:00"):
            with self.assertRaises(ValueError):
                finish(s,assignment(installed_on=dt),position(),as_of="2027-01-14 12:00:00")
        event,_=finish(s,assignment(installed_on="2027-01-12 00:00:00"),position())
        self.assertEqual(event["completed_on"],date(2027,1,12))

    def test_fixed_anchor_and_stale_cycle(self):
        s=schedule(recurrence_mode="Fixed Anchor")
        _,updates=finish(s,assignment(),position())
        self.assertEqual(updates["next_due"],date(2027,4,10))
        with self.assertRaises(ValueError):
            finish(dict(s,**updates),assignment(),position(),expected_sequence=1)

    def test_selection_requires_exact_installation(self):
        row=dict(schedule=schedule()["schedule_key"],sequence=1,revision=1,
                 due="2027-01-10",completed_on="2027-01-12",assignment="ASSIGN-001",equipment="AC-001")
        self.assertEqual(ac.validate_selection([row])[0]["assignment"],"ASSIGN-001")
        for bad in ({k:v for k,v in row.items() if k!="assignment"},dict(row,quantity=1),dict(row,equipment="")):
            with self.assertRaises(ValueError):
                ac.validate_selection([bad])
        with self.assertRaises(ValueError):
            ac.validate_selection([row,row])


    def test_due_groups_follow_unit_and_current_location(self):
        one=ac.worklist_row(schedule(),assignment(),position(),as_of="2027-01-14 12:00:00")
        two=ac.worklist_row(schedule("UNIT-002"),assignment("UNIT-002",name="ASSIGN-002"),
            position(department="Other"),as_of="2027-01-14 12:00:00")
        result=ac.due_groups([one,two],company="Synthetic Plant",through="2027-01-15",locations=["Office"])
        self.assertEqual([r["operational_asset"] for r in result[0][1]],["UNIT-001","UNIT-002"])
        dest=ac.worklist_row(schedule(),assignment(equipment="AC-002",name="ASSIGN-003"),
            position("AC-002",physical_location="Staff House"),as_of="2027-01-14 12:00:00")
        groups=ac.due_groups([dest,two],company="Synthetic Plant",through="2027-01-15",
                            locations=["Office","Staff House"])
        self.assertEqual([loc for loc,_ in groups],["Office","Staff House"])
        with self.assertRaises(ValueError):
            ac.due_groups([one,dest],company="Synthetic Plant",through="2027-01-15",
                          locations=["Office","Staff House"])


    def test_room_is_position_detail_and_historical_snapshot(self):
        p=position(aircon_room="Conference Room")
        s=schedule()
        row=ac.worklist_row(s,assignment(),p,as_of="2027-01-14 12:00:00")
        self.assertEqual(row["room"],"Conference Room")
        self.assertEqual(row["physical_location"],"Office")
        event,_=finish(s,assignment(),p)
        self.assertEqual(event["room"],"Conference Room")
        moved=ac.worklist_row(s,assignment(equipment="AC-002",name="ASSIGN-002"),
            position("AC-002",aircon_room="Bedroom",physical_location="Staff House"),
            as_of="2027-01-14 12:00:00")
        self.assertEqual(moved["room"],"Bedroom")
        self.assertEqual(event["room"],"Conference Room")
        self.assertIsNone(ac.worklist_row(s,assignment(),position(),
            as_of="2027-01-14 12:00:00")["room"])
        self.assertEqual(ac.due_groups([row],company="Synthetic Plant",through="2027-01-15",
            locations=["Office"],room="Other"),[])
