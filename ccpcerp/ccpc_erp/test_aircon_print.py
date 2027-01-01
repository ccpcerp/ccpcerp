"""Synthetic print contracts; browser/physical printer acceptance is separate."""
import unittest
from ccpcerp.ccpc_erp.aircon_print import render_worklist
from ccpcerp.ccpc_erp.test_aircon_state import unit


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
        self.assertEqual(html.count("Area In-Charge / Date"),2)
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
        self.assertIn("Actual cleaning date",html)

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
