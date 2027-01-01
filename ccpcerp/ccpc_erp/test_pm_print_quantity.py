"""Printable quantity contract; synthetic worklist only."""
import unittest
from ccpcerp.ccpc_erp.pm_print import render_worklist
from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES


def report(category, quantity, uom):
    return dict(company="Synthetic Plant", department="Synthetic Dept", section=None,
                category=category, through="2027-01-05", printed_at="2027-01-05T08:00:00+08:00",
                start=None, include_overdue=True, unavailable_count=0, rows=[dict(
                    category=category, planned_quantity=quantity, quantity_uom=uom,
                    lubricant=None, lubricant_specification="Approved example",
                    due="2027-01-04", overdue=True, equipment_number="SYN-01",
                    equipment_description="Synthetic Equipment", section=None,
                    physical_location=None, maintenance_point="Drive bearing",
                    sequence=1, revision=1, last_completion=None)])


class TestPMPrintQuantity(unittest.TestCase):
    def test_required_quantity_in_every_category(self):
        for category in CATEGORIES:
            with self.subTest(category=category):
                html = render_worklist(report(category, 12.5, "g"))
                self.assertIn("Lubricant / required qty", html)
                self.assertIn("<strong>12.5 g</strong>", html)
                self.assertIn("DUE FOR " + category.upper(), html)

    def test_missing_quantity_is_not_zero(self):
        for quantity, uom in ((None, None), (10, None)):
            html = render_worklist(report("Greasing", quantity, uom))
            self.assertIn("Quantity not configured", html)
            self.assertNotIn("<strong>0", html)

    def test_unit_is_escaped_and_not_converted(self):
        html = render_worklist(report("Change Oil", 1.25, "<unit>"))
        self.assertIn("<strong>1.25 &lt;unit&gt;</strong>", html)
        self.assertNotIn("<unit>", html)


    def test_many_points_one_equipment_row(self):
        data = report("Greasing", 50, "g")
        first = data["rows"][0]
        data["rows"] = [dict(first, maintenance_point="Bearing "+str(i))
                        for i in range(1, 13)]
        html = render_worklist(data)
        self.assertEqual(html.split("<tbody>")[1].count("<tr>"), 1)
        self.assertIn("Required total: 600 g", html)
        self.assertIn("Equipment: 1", html)
        self.assertIn("Outstanding activities: 12", html)
        self.assertIn("12. Bearing 12", html)

    def test_group_total_not_multiplied_by_point_count(self):
        data = report("Greasing", 600, "g")
        data["rows"][0]["maintenance_point"] = "All 12 bearings"
        html = render_worklist(data)
        self.assertIn("<strong>600 g</strong>", html)
        self.assertEqual(html.split("<tbody>")[1].count("<tr>"), 1)

    def test_mixed_lubricant_units_and_due_dates(self):
        data = report("Greasing", 50, "g")
        first = data["rows"][0]
        data["rows"] += [
            dict(first, maintenance_point="Tail bearing", planned_quantity=25,
                 due="2027-01-05", overdue=False),
            dict(first, maintenance_point="Special bearing", planned_quantity=1.25,
                 lubricant_specification="Different grease", quantity_uom="kg"),
            dict(first, maintenance_point="Fourth bearing", planned_quantity=None,
                 quantity_uom=None),
            dict(first, equipment_number="SYN-02", maintenance_point="Drive bearing")]
        html = render_worklist(data)
        self.assertEqual(html.split("<tbody>")[1].count("<tr>"), 2)
        self.assertIn("Known subtotal: 75 g", html)
        self.assertIn("Known subtotal: 1.25 kg", html)
        self.assertIn("Quantity not configured", html)
        self.assertIn("2: 2027-01-05", html)
        self.assertIn("Equipment: 2", html)
        self.assertIn("do not mark the whole row complete", html)

    def test_duplicate_task_not_double_counted(self):
        data = report("Greasing", 50, "g")
        data["rows"].append(dict(data["rows"][0]))
        with self.assertRaises(ValueError):
            render_worklist(data)
