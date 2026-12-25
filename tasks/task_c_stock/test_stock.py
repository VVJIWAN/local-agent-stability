import unittest

from records import Move, parse_moves, parse_qty
from stock import balances, low_stock, net_change, top_movers


class TestRecords(unittest.TestCase):
    def test_parse_qty_valid(self):
        self.assertEqual(parse_qty("1"), 1)
        self.assertEqual(parse_qty(" 250 "), 250)

    def test_parse_qty_rejects_invalid(self):
        for bad in ("-3", "2.5", "ten", ""):
            with self.assertRaises(ValueError):
                parse_qty(bad)

    def test_parse_qty_rejects_zero(self):
        with self.assertRaises(ValueError):
            parse_qty("0")

    def test_parse_moves_normalizes_sku(self):
        parsed = parse_moves(["ab-1;in;5", "AB-1;out;2"])
        self.assertEqual([m.sku for m in parsed], ["AB-1", "AB-1"])

    def test_parse_moves_skips_comments_and_blanks(self):
        rows = ["", "  # header", "A1;IN;5;3", "B2;out;1"]
        parsed = parse_moves(rows)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], Move("A1", "in", 5, 3))
        self.assertEqual(parsed[1], Move("B2", "out", 1, 1))


class TestStock(unittest.TestCase):
    def test_balances_allows_stock_to_reach_zero(self):
        moves = [Move("A", "in", 5, 1), Move("A", "out", 5, 2), Move("B", "in", 3, 2)]
        self.assertEqual(balances(moves), {"A": 0, "B": 3})

    def test_balances_rejects_negative_stock(self):
        with self.assertRaises(ValueError):
            balances([Move("A", "in", 2, 1), Move("A", "out", 3, 2)])

    def test_low_stock_includes_items_at_limit(self):
        levels = {"A": 5, "B": 2, "C": 9}
        limits = {"C": 5, "B": 4, "A": 5, "D": 1}
        self.assertEqual(low_stock(levels, limits), ["A", "B", "D"])

    def test_top_movers_breaks_ties_by_name(self):
        moves = [
            Move("C", "out", 4),
            Move("A", "out", 4),
            Move("B", "out", 9),
            Move("D", "in", 50),
        ]
        self.assertEqual(top_movers(moves, 3), [("B", 9), ("A", 4), ("C", 4)])

    def test_net_change_within_days(self):
        moves = [
            Move("A", "in", 10, 1),
            Move("A", "out", 4, 2),
            Move("B", "in", 7, 3),
            Move("B", "out", 1, 9),
        ]
        self.assertEqual(net_change(moves, 2, 3), 3)


if __name__ == "__main__":
    unittest.main()
