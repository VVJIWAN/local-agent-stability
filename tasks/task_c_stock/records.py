"""Parse stock movement records from compact text lines."""

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Move:
    sku: str
    kind: str
    qty: int
    day: int = 1


def parse_qty(value: str) -> int:
    """Quantities are whole numbers of at least 1."""
    text = value.strip()
    if not text.lstrip("-").isdigit():
        raise ValueError(f"invalid quantity: {value!r}")
    qty = int(text)
    if qty < 0:
        raise ValueError(f"quantity out of range: {value!r}")
    return qty


def parse_moves(raw_lines: List[str]) -> List[Move]:
    """Parse lines of the form 'sku;in|out;qty[;day]'. SKUs are case-insensitive and stored in upper case."""
    moves: List[Move] = []
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split(";")]
        if len(fields) not in (3, 4):
            raise ValueError(f"malformed record: {raw!r}")
        sku = fields[0]
        if not sku:
            raise ValueError(f"empty sku: {raw!r}")
        kind = fields[1].lower()
        if kind not in ("in", "out"):
            raise ValueError(f"unknown kind: {fields[1]!r}")
        qty = parse_qty(fields[2])
        day = int(fields[3]) if len(fields) == 4 else 1
        if day < 1 or day > 366:
            raise ValueError(f"day out of range: {raw!r}")
        moves.append(Move(sku=sku, kind=kind, qty=qty, day=day))
    return moves
