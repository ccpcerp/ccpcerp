"""Pure PM state and request validation tests; no site or SQL."""
from datetime import date
import unittest

from ccpcerp.ccpc_erp import pm_state as s


class TestPMState(unittest.TestCase):
    def schedule(self, **changes):
        args = dict(equipment="SYN-01", category="Greasing", maintenance_point="Drive bearing",
                    first_due="2027-01-04", earliest_completion="2027-01-01",
                    recurrence_mode="Completion Based", interval_count=30, interval_unit="Days")
        args.update(changes)
        values = s.initial_state(**args)
        return dict(values, equipment=args["equipment"], category=args["category"],
                    maintenance_point=args["maintenance_point"])

    def row(self, schedule, **changes):
        args = dict(expected_sequence=schedule["occurrence_sequence"],
                    expected_revision=schedule["revision"], expected_due=schedule["next_due"],
                    completed_on="2027-01-05", today="2027-01-07")
        args.update(changes)
        return s.transition(schedule, **args)

    def test_normalized_point_identity(self):
        self.assertEqual(s.schedule_key("SYN-01", "Greasing", "Drive bearing"),
                         s.schedule_key("SYN-01", "Greasing", "DRIVE  bearing"))
        self.assertNotEqual(s.schedule_key("SYN-01", "Greasing", "Drive bearing"),
                            s.schedule_key("SYN-01", "Motor Greasing", "Drive bearing"))

    def test_different_equipment_and_points(self):
        self.assertNotEqual(self.schedule()["schedule_key"], self.schedule(equipment="SYN-02")["schedule_key"])
        self.assertNotEqual(self.schedule()["schedule_key"], self.schedule(maintenance_point="Other bearing")["schedule_key"])

    def test_completion_updates_only_schedule_state(self):
        schedule = self.schedule()
        before = dict(schedule)
        event, updates = self.row(schedule)
        self.assertEqual(schedule, before)
        self.assertEqual(event["original_due"], date(2027, 1, 4))
        self.assertEqual(event["completed_on"], date(2027, 1, 5))
        self.assertEqual(event["next_due_at_completion"], date(2027, 2, 4))
        self.assertEqual(updates["next_due"], date(2027, 2, 4))
        self.assertEqual(updates["occurrence_sequence"], 2)
        self.assertEqual(updates["recurrence_cycle"], 0)
        self.assertEqual(updates["recurrence_anchor"], updates["next_due"])

    def test_stale_replay_and_wrong_revision(self):
        schedule = self.schedule()
        _, update = self.row(schedule)
        newer = dict(schedule, **update)
        for changes in (dict(expected_sequence=1), dict(expected_revision=2),
                        dict(expected_due="2027-01-04")):
            with self.assertRaises(ValueError):
                self.row(newer, **changes)

    def test_unique_monotonic_cycle_key(self):
        schedule = self.schedule()
        first, update = self.row(schedule)
        second, _ = self.row(dict(schedule, **update), completed_on="2027-02-04", today="2027-02-04")
        self.assertNotEqual(first["occurrence_key"], second["occurrence_key"])
        self.assertEqual(first["occurrence_key"], s.occurrence_key(schedule["schedule_key"], 1))

    def test_same_day_repeat_rejected(self):
        schedule = self.schedule()
        _, update = self.row(schedule)
        with self.assertRaises(ValueError):
            self.row(dict(schedule, **update), completed_on="2027-01-05")

    def test_fixed_anchor_advances_without_skipping(self):
        schedule = self.schedule(recurrence_mode="Fixed Anchor", interval_count=1, interval_unit="Months")
        _, update = self.row(schedule, completed_on="2027-03-05", today="2027-03-05")
        self.assertEqual(update["next_due"], date(2027, 2, 4))
        self.assertEqual(update["recurrence_anchor"], date(2027, 1, 4))
        self.assertEqual(update["recurrence_cycle"], 1)

    def test_bad_baselines_and_identity(self):
        for args in (dict(earliest_completion="2027-01-05"), dict(interval_count=True),
                     dict(first_due="2027-1-4"), dict(category="Unknown")):
            with self.assertRaises(ValueError):
                self.schedule(**args)
        with self.assertRaises(ValueError):
            self.row(dict(self.schedule(), equipment="OTHER"))
        with self.assertRaises(ValueError):
            self.row(dict(self.schedule(), status="Inactive"))

    def test_quantity_absence_vs_zero(self):
        self.assertEqual(s.quantity(None, None), (0, 0.0, None))
        self.assertEqual(s.quantity(0, "kg"), (1, 0.0, "kg"))
        self.assertEqual(s.quantity(0.125, "kg"), (1, 0.125, "kg"))
        for value, unit in ((None, "kg"), (1, None), (-1, "kg"), (True, "kg"),
                            (float("nan"), "kg"), (0.1234, "kg")):
            with self.assertRaises(ValueError):
                s.quantity(value, unit)
        with self.assertRaises(ValueError):
            s.quantity(0, "kg", positive=True)

    def request(self, name="PM-S-A", **changes):
        return dict(dict(schedule=name, sequence=1, revision=1, due="2027-01-04",
                         completed_on="2027-01-05"), **changes)

    def test_explicit_selection_sorted_and_dates(self):
        rows = [self.request("PM-S-B"), self.request("PM-S-A", completed_on="2027-01-04")]
        result = s.validate_selection(rows)
        self.assertEqual([r["schedule"] for r in result], ["PM-S-A", "PM-S-B"])
        self.assertEqual(result[0]["completed_on"], date(2027, 1, 4))
        self.assertEqual(result[1]["completed_on"], date(2027, 1, 5))

    def test_invalid_batch_and_injected_fields(self):
        for rows in ([], [self.request()] * 2, [self.request(completed_on="")],
                     [self.request(recorded_by="someone")], [self.request(sequence=True)],
                     [self.request(str(i)) for i in range(201)]):
            with self.assertRaises(ValueError):
                s.validate_selection(rows)

    def test_max_batch(self):
        self.assertEqual(len(s.validate_selection([self.request(str(i)) for i in range(200)])), 200)
