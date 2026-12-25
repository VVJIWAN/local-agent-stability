"""Behaviour the visible tests do not cover. Run with the folder under test on sys.path; the agent never sees this."""
import unittest

from records import Move, parse_moves, parse_qty
from stock import balances, low_stock, net_change, top_movers


class Extra(unittest.TestCase):
    def test_moves(self):
        self.assertEqual(parse_moves([" x1 ; Out ; 7 ; 366 "]), [Move("X1", "out", 7, 366)])
        for bad in ("a;in", "a;in;1;2;3", ";in;1", "a;move;1", "a;in;1;0", "a;in;1;367", "a;in;0", "a;in;x"):
            with self.assertRaises(ValueError, msg=bad):
                parse_moves([bad])
        self.assertEqual(parse_moves([]), [])
        self.assertEqual(parse_qty("007"), 7)

    def test_balances(self):
        self.assertEqual(balances([]), {})
        self.assertEqual(balances([Move("A", "out", 3, 5), Move("A", "in", 3, 2)]), {"A": 0})
        for bad in ([Move("A", "out", 1)], [Move("A", "in", 5, 3), Move("A", "out", 5, 2)]):
            with self.assertRaises(ValueError):
                balances(bad)

    def test_low_stock(self):
        self.assertEqual(low_stock({"A": 6}, {"A": 5}), [])
        self.assertEqual(low_stock({}, {"Z": 0, "B": 3}), ["B", "Z"])
        self.assertEqual(low_stock({"A": 0}, {}), [])

    def test_top_movers(self):
        moves = [Move("B", "out", 1), Move("A", "out", 1), Move("B", "out", 1), Move("C", "in", 9)]
        self.assertEqual(top_movers(moves, 5), [("B", 2), ("A", 1)])
        self.assertEqual(top_movers(moves, 1), [("B", 2)])
        self.assertEqual(top_movers(moves, 0), [])

    def test_net_change(self):
        moves = [Move("A", "in", 4, 2), Move("A", "out", 1, 4)]
        self.assertEqual([net_change(moves, a, b) for a, b in ((2, 4), (3, 4), (4, 2), (5, 9))], [3, -1, 0, 0])


if __name__ == "__main__":
    unittest.main()
