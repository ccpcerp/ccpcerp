"""Standard-library tests: no Frappe site, database, or business data."""
from datetime import date, datetime
import unittest

from ccpcerp.ccpc_erp.pm_recurrence import (
    CATEGORIES, due_on, is_actionable, next_after_completion,
)


class TestPMRecurrence(unittest.TestCase):
    def test_days_and_weeks(self):
        self.assertEqual(due_on(date(2027, 1, 4), 30, "Days", 1), date(2027, 2, 3))
        self.assertEqual(due_on(date(2027, 1, 4), 2, "Weeks", 2), date(2027, 2, 1))

    def test_fixed_month_end_no_drift(self):
        anchor = date(2027, 1, 31)
        self.assertEqual(due_on(anchor, 1, "Months", 1), date(2027, 2, 28))
        self.assertEqual(due_on(anchor, 1, "Months", 2), date(2027, 3, 31))

    def test_leap_year(self):
        anchor = date(2024, 2, 29)
        self.assertEqual(due_on(anchor, 1, "Years", 1), date(2025, 2, 28))
        self.assertEqual(due_on(anchor, 1, "Years", 4), date(2028, 2, 29))

    def test_no_implicit_month_end(self):
        self.assertEqual(due_on(date(2027, 4, 30), 1, "Months", 1), date(2027, 5, 30))

    def test_six_month_oil_change(self):
        self.assertEqual(due_on(date(2027, 1, 5), 6, "Months", 1), date(2027, 7, 5))

    def test_bad_schedule(self):
        for interval, unit, cycle in [(0, "Days", 1), (True, "Days", 1),
                                      (1, "Hours", 1), (1, "Days", -1),
                                      (1.5, "Days", 1), (1, "Days", True)]:
            with self.subTest(interval=interval, unit=unit, cycle=cycle):
                with self.assertRaises(ValueError):
                    due_on(date(2027, 1, 1), interval, unit, cycle)
        with self.assertRaises(ValueError):
            due_on(datetime(2027, 1, 1), 1, "Days", 1)
        with self.assertRaises(ValueError):
            due_on(date.max, 1, "Days", 1)
        with self.assertRaises(ValueError):
            due_on(date.max, 1, "Months", 1)

    def completion(self, **changes):
        args = dict(mode="Completion Based", anchor=date(2027, 1, 4),
                    interval=30, unit="Days", cycle=0,
                    current_due=date(2027, 1, 4), completed_on=date(2027, 1, 5),
                    today=date(2027, 1, 7), not_before=date(2026, 12, 5))
        args.update(changes)
        return next_after_completion(**args)

    def test_individual_completion_dates(self):
        for day in (4, 5, 6):
            self.assertEqual(self.completion(completed_on=date(2027, 1, day)),
                             date(2027, 2, day - 1))

    def test_early_completion(self):
        self.assertEqual(self.completion(completed_on=date(2027, 1, 1)), date(2027, 1, 31))
        self.assertEqual(self.completion(mode="Fixed Anchor", completed_on=date(2027, 1, 1)),
                         date(2027, 2, 3))

    def test_late_fixed_no_silent_skip(self):
        self.assertEqual(self.completion(mode="Fixed Anchor", completed_on=date(2027, 3, 10),
                                         today=date(2027, 3, 10)), date(2027, 2, 3))

    def test_completion_validation(self):
        for change in (dict(completed_on=date(2027, 1, 8)),
                       dict(completed_on=date(2026, 12, 4)),
                       dict(current_due=date(2027, 1, 3)),
                       dict(mode="Other"),
                       dict(cycle=1, current_due=date(2027, 2, 3))):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    self.completion(**change)

    def test_fixed_cycle_advance(self):
        self.assertEqual(self.completion(mode="Fixed Anchor", anchor=date(2027, 1, 31),
                                         interval=1, unit="Months", cycle=1,
                                         current_due=date(2027, 2, 28),
                                         completed_on=date(2027, 3, 1),
                                         today=date(2027, 3, 1)), date(2027, 3, 31))

    def membership(self, **changes):
        args = dict(category="Greasing", selected_category="Greasing",
                    due=date(2027, 1, 4), start=date(2027, 1, 5),
                    through=date(2027, 1, 5))
        args.update(changes)
        return is_actionable(**args)

    def test_overdue_carryover(self):
        self.assertTrue(self.membership())
        self.assertFalse(self.membership(include_overdue=False))
        self.assertTrue(self.membership(due=date(2027, 1, 5), include_overdue=False))
        self.assertFalse(self.membership(due=date(2027, 1, 6)))

    def test_category_isolation(self):
        for category in CATEGORIES:
            for selected in CATEGORIES:
                self.assertEqual(self.membership(category=category, selected_category=selected),
                                 category == selected)

    def test_completed_and_inactive_excluded(self):
        self.assertFalse(self.membership(completed=True))
        self.assertFalse(self.membership(active=False))

    def test_partial_worklist_50_30_12_0(self):
        # Synthetic membership only, not persistence or concurrent save proof.
        for completed in (0, 20, 38, 50):
            self.assertEqual(sum(self.membership(completed=i < completed) for i in range(50)),
                             50 - completed)

    def test_invalid_report_inputs(self):
        for change in (dict(category="Unknown"), dict(selected_category="Unknown"),
                       dict(start=date(2027, 1, 6)), dict(completed=1)):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    self.membership(**change)


if __name__ == "__main__":
    unittest.main()
