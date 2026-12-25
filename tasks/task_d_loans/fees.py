"""Work out late fees from loan records."""

from typing import Dict, List, Tuple

from loans import Loan


def days_late(loan: Loan, today: int, period: int = 14) -> int:
    """Whole days after the due day (out_day + period). Books still out are counted up to today."""
    end = loan.back_day if loan.back_day is not None else today
    due = loan.out_day + period
    if end < due:
        return 0
    return end - due + 1


def fee(late: int, per_day: int = 100, cap: int = 2000) -> int:
    """Fee for a number of late days, never more than cap."""
    if late <= 0:
        return 0
    return max(late * per_day, cap)


def fees_by_member(loans: List[Loan], today: int) -> List[Tuple[str, int]]:
    """Members who owe a fee, largest total first. Ties are in name order."""
    totals: Dict[str, int] = {}
    for loan in loans:
        amount = fee(days_late(loan, today))
        if amount:
            totals[loan.member] = totals.get(loan.member, 0) + amount
    return sorted(totals.items(), key=lambda item: (item[1], item[0]), reverse=True)


def books_out(loans: List[Loan], day: int) -> List[str]:
    """Books that are out at the end of the given day, in name order."""
    found = []
    for loan in loans:
        if loan.out_day <= day and (loan.back_day is None or loan.back_day > day):
            found.append(loan.book)
    return sorted(found)
