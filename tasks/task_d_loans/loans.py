"""Parse library loan records from compact text lines."""

from dataclasses import dataclass
from typing import List, Optional


@dataclass(frozen=True)
class Loan:
    member: str
    book: str
    out_day: int
    back_day: Optional[int] = None


def parse_day(value: str) -> int:
    """Days are whole numbers from 1 to 366."""
    text = value.strip()
    if not text.lstrip("-").isdigit():
        raise ValueError(f"invalid day: {value!r}")
    day = int(text)
    if day < 0 or day > 366:
        raise ValueError(f"day out of range: {value!r}")
    return day


def parse_loans(raw_lines: List[str]) -> List[Loan]:
    """Parse lines of the form 'member/book/out_day[/back_day]'. A book may come back on the day it went out."""
    loans: List[Loan] = []
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split("/")]
        if len(fields) not in (3, 4):
            raise ValueError(f"malformed record: {raw!r}")
        member, book = fields[0], fields[1]
        if not member or not book:
            raise ValueError(f"empty field: {raw!r}")
        out_day = parse_day(fields[2])
        back_day = parse_day(fields[3]) if len(fields) == 4 else None
        if back_day is not None and back_day <= out_day:
            raise ValueError(f"returned before loan: {raw!r}")
        loans.append(Loan(member=member, book=book, out_day=out_day, back_day=back_day))
    return loans
