import unittest

from fees import books_out, days_late, fee, fees_by_member
from loans import Loan, parse_day, parse_loans


class TestLoans(unittest.TestCase):
    def test_parse_day_valid_bounds(self):
        self.assertEqual(parse_day("1"), 1)
        self.assertEqual(parse_day(" 366 "), 366)

    def test_parse_day_rejects_invalid(self):
        for bad in ("-1", "367", "1.5", "mon"):
            with self.assertRaises(ValueError):
                parse_day(bad)

    def test_parse_day_rejects_zero(self):
        with self.assertRaises(ValueError):
            parse_day("0")

    def test_parse_loans_allows_same_day_return(self):
        self.assertEqual(parse_loans(["kim/atlas/10/10"]), [Loan("kim", "atlas", 10, 10)])

    def test_parse_loans_skips_comments_and_blanks(self):
        rows = ["", "  # header", "kim/atlas/10/20", "lee/novel/12"]
        parsed = parse_loans(rows)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0], Loan("kim", "atlas", 10, 20))
        self.assertEqual(parsed[1], Loan("lee", "novel", 12, None))


class TestFees(unittest.TestCase):
    def test_days_late_starts_after_due_day(self):
        self.assertEqual(days_late(Loan("kim", "atlas", 10, 24), today=50), 0)
        self.assertEqual(days_late(Loan("kim", "atlas", 10, 27), today=50), 3)

    def test_days_late_counts_books_still_out(self):
        self.assertEqual(days_late(Loan("kim", "atlas", 10), today=20), 0)

    def test_fee_is_capped(self):
        self.assertEqual(fee(3), 300)
        self.assertEqual(fee(90), 2000)

    def test_fees_by_member_breaks_ties_by_name(self):
        loans = [
            Loan("park", "b1", 1, 65),
            Loan("kim", "b2", 1, 65),
            Loan("lee", "b3", 1, 5),
            Loan("choi", "b4", 1, 65),
            Loan("choi", "b5", 1, 65),
        ]
        self.assertEqual(fees_by_member(loans, today=100), [("choi", 4000), ("kim", 2000), ("park", 2000)])

    def test_books_out_on_day(self):
        loans = [Loan("kim", "novel", 5, 9), Loan("lee", "atlas", 8), Loan("park", "guide", 10)]
        self.assertEqual(books_out(loans, 8), ["atlas", "novel"])
        self.assertEqual(books_out(loans, 9), ["atlas"])


if __name__ == "__main__":
    unittest.main()
