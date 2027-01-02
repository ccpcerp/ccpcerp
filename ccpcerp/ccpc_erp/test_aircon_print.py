"""Synthetic print contracts; browser/physical printer acceptance is separate."""
import unittest
from ccpcerp.ccpc_erp.aircon_print import render_worklist
from ccpcerp.ccpc_erp import aircon_asset_state as ac


def unit(equipment="AC-01", **changes):
    identity=changes.pop("operational_asset","UNIT-"+equipment)
    first=changes.pop("first_due","2027-01-10")
    row=ac.initial_state(operational_asset=identity,company="Synthetic Plant",
        first_due=first,earliest_completion="2027-01-01",interval_count=3,
        interval_unit="Months",recurrence_mode="Completion Based")
    return dict(row,**dict(dict(equipment=equipment,equipment_asset_assignment="ASSIGN-"+identity,
        physical_location="Staff House",room="Room 1",department="Nearest Department"),**changes))



def render(rows, **changes):
    args = dict(company="Synthetic Plant", through="2027-01-15",
                locations=["Admin", "Staff House"], printed_at="2027-01-15T08:00:00+08:00")
    args.update(changes)
    return render_worklist(rows, **args)


class TestAirconPrint(unittest.TestCase):
    def test_building_grouping_not_department(self):
        html = render([unit("AC-01"), unit("AC-02",department="Other Dept"),
                       unit("AC-03",physical_location="Admin")])
        self.assertEqual(html.count("<section>"),2)
        self.assertEqual(html.count("<h2>Staff House</h2>"),1)
        self.assertEqual(html.count("<strong>Verified by:</strong>"),2)
        self.assertEqual(html.count("Area Incharge"),2)
        self.assertIn("Outstanding aircon units: 3",html)
        for value in ("Nearest Department","Other Dept","Supervisor"):
            self.assertNotIn(value,html)

    def test_due_and_room_filter(self):
        html = render([unit("AC-01"), unit("AC-02",room="Room 2"),
                       unit("AC-03",first_due="2027-02-01"),
                       dict(unit("AC-04"),status="Inactive")],room="Room 1")
        self.assertIn("AC-01",html)
        for value in ("AC-02","AC-03","AC-04"):
            self.assertNotIn(value,html)
        self.assertIn("Date Performed",html)

    def test_html_escaping(self):
        html = render([dict(unit(),equipment_description="<script>bad</script>")])
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;",html)
        self.assertNotIn("<script>",html)

    def test_empty_list_no_verification_block(self):
        html = render([])
        self.assertIn("No outstanding aircon cleaning activities",html)
        self.assertNotIn("Verified by:",html)

    def test_reject_unadmitted_building(self):
        with self.assertRaises(ValueError):
            render([unit(physical_location="Other Building")])


    def test_multiple_units_same_position_and_printed_evidence(self):
        html=render([unit("AC-01",operational_asset="UNIT-A"),
                     unit("AC-01",operational_asset="UNIT-B")])
        for value in ("UNIT-A","UNIT-B","ASSIGN-UNIT-A","ASSIGN-UNIT-B","Cycle: 1","Rev: 1"):
            self.assertIn(value,html)
        self.assertIn("Outstanding aircon units: 2",html)
        with self.assertRaises(ValueError):
            render([unit("AC-01"),unit("AC-01")])


    def test_existing_controlled_form_layout(self):
        html=render([unit()])
        for value in ("EQUIPMENT SERVICING CHECKLIST","CCPC EMD F004","Revision No. 02",
                      "01 April 2022","ERPNext review draft","Task: Air Conditioning Unit Servicing",
                      "Item No.","Equipment No.","Description","Frequency","Location","Due Date",
                      "Date Performed","Remarks","Conducted by:","Maintenance Technician",
                      "Verified by:","Area Incharge","J.O. ACCEPTANCE CHECKLIST","YES","NO",
                      "Task Completed.","All machine parts were re-installed and equipment",
                      "All Tools and replaced parts are taken away from the area.",
                      "Every 3 Months","10 Jan 2027"):
            self.assertIn(value,html)
        self.assertIn("<td class='check'></td>",html)
