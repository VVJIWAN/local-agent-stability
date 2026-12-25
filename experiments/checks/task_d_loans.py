"""Behaviour the visible tests do not cover. Run with the folder under test on sys.path; the agent never sees this."""
import unittest

from fees import books_out, days_late, fee, fees_by_member
from loans import Loan, parse_loans


class Extra(unittest.TestCase):
    def test_loans(self):
        self.assertEqual(parse_loans([" kim / atlas / 3 / 4 "]), [Loan("kim", "atlas", 3, 4)])
        for bad in ("a/b", "a/b/1/2/3", "/b/1", "a//1", "a/b/5/4", "a/b/0", "a/b/1/0", "a/b/x"):
            with self.assertRaises(ValueError, msg=bad):
                parse_loans([bad])

    def test_days_late(self):
        self.assertEqual([days_late(Loan("a", "b", 10, d), 99) for d in (10, 23, 24, 25)], [0, 0, 0, 1])
        self.assertEqual(days_late(Loan("a", "b", 10), 30), 6)
        self.assertEqual(days_late(Loan("a", "b", 10, 15), 20, period=3), 2)

    def test_fee(self):
        self.assertEqual([fee(n) for n in (-1, 0, 1, 19, 20, 21)], [0, 0, 100, 1900, 2000, 2000])
        self.assertEqual(fee(5, per_day=10, cap=30), 30)

    def test_members(self):
        self.assertEqual(fees_by_member([Loan("a", "b", 1, 2)], 50), [])
        self.assertEqual(fees_by_member([Loan("b", "x", 1), Loan("a", "y", 1, 18)], 17), [("a", 300), ("b", 200)])

    def test_books_out(self):
        loans = [Loan("a", "x", 5, 5), Loan("a", "y", 6)]
        self.assertEqual([books_out(loans, d) for d in (4, 5, 6)], [[], [], ["y"]])


if __name__ == "__main__":
    unittest.main()
