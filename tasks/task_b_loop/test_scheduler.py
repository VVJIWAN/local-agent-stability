import unittest

from parser import Slot, parse_hhmm, parse_slots
from scheduler import merge_busy, overlaps, select_non_overlapping, total_gap_minutes


class TestParser(unittest.TestCase):
    def test_parse_hhmm_valid_bounds(self):
        self.assertEqual(parse_hhmm("00:00"), 0)
        self.assertEqual(parse_hhmm("09:30"), 570)
        self.assertEqual(parse_hhmm("24:00"), 1440)

    def test_parse_hhmm_rejects_invalid(self):
        for bad in ("24:01", "25:00", "-1:00", "12:60", "1200"):
            with self.assertRaises(ValueError):
                parse_hhmm(bad)

    def test_parse_slots_rejects_duplicate_id(self):
        with self.assertRaises(ValueError):
            parse_slots(["a,09:00-10:00", "a,11:00-12:00"])

    def test_parse_slots_rejects_zero_length(self):
        with self.assertRaises(ValueError):
            parse_slots(["z,10:00-10:00"])

    def test_parse_slots_skips_comments_and_blanks(self):
        rows = ["", "  # header", "a,09:00-10:00,2", "b,10:00-11:00"]
        parsed = parse_slots(rows)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], Slot("a", 540, 600, 2))
        self.assertEqual(parsed[1], Slot("b", 600, 660, 0))


class TestScheduler(unittest.TestCase):
    def test_adjacent_slots_do_not_overlap(self):
        a = Slot("a", 540, 600)
        b = Slot("b", 600, 660)
        self.assertFalse(overlaps(a, b))
        self.assertFalse(overlaps(b, a))

    def test_merge_busy_merges_adjacent_and_overlapping(self):
        slots = [
            Slot("a", 540, 600),
            Slot("b", 600, 660),
            Slot("c", 630, 720),
            Slot("d", 780, 840),
        ]
        self.assertEqual(merge_busy(slots), [(540, 720), (780, 840)])

    def test_select_non_overlapping_prefers_higher_priority_on_same_end(self):
        slots = [
            Slot("low", 540, 600, priority=1),
            Slot("high", 550, 600, priority=5),
            Slot("next", 600, 660, priority=0),
        ]
        chosen = select_non_overlapping(slots)
        self.assertEqual([s.slot_id for s in chosen], ["high", "next"])

    def test_select_non_overlapping_max_count(self):
        slots = [
            Slot("long", 540, 720, priority=10),
            Slot("s1", 540, 600, priority=1),
            Slot("s2", 600, 660, priority=1),
            Slot("s3", 660, 720, priority=1),
        ]
        chosen = select_non_overlapping(slots)
        self.assertEqual([s.slot_id for s in chosen], ["s1", "s2", "s3"])

    def test_total_gap_minutes_with_clipping(self):
        slots = [
            Slot("early", 480, 570),
            Slot("mid", 600, 660),
            Slot("late", 700, 800),
        ]
        self.assertEqual(total_gap_minutes(slots, 540, 720), 70)


if __name__ == "__main__":
    unittest.main()
