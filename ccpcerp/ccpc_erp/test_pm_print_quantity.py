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
