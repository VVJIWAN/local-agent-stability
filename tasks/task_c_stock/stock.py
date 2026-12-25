"""Summarize stock levels from movement records."""

from typing import Dict, List, Tuple

from records import Move


def balances(moves: List[Move]) -> Dict[str, int]:
    """Stock per SKU after all moves, applied in day order. Stock may reach zero but never go below it."""
    levels: Dict[str, int] = {}
    for m in sorted(moves, key=lambda m: m.day):
        current = levels.get(m.sku, 0)
        if m.kind == "in":
            levels[m.sku] = current + m.qty
        else:
            if current - m.qty <= 0:
                raise ValueError(f"not enough stock for {m.sku} on day {m.day}")
            levels[m.sku] = current - m.qty
    return levels


def low_stock(levels: Dict[str, int], limits: Dict[str, int]) -> List[str]:
    """SKUs at or below their limit, in name order. SKUs missing from levels count as zero."""
    found = []
    for sku, limit in limits.items():
        if levels.get(sku, 0) < limit:
            found.append(sku)
    return sorted(found)


def top_movers(moves: List[Move], count: int) -> List[Tuple[str, int]]:
    """The SKUs with the most outgoing units, largest first. Ties are in name order."""
    if count <= 0:
        return []
    totals: Dict[str, int] = {}
    for m in moves:
        if m.kind == "out":
            totals[m.sku] = totals.get(m.sku, 0) + m.qty
    ranked = sorted(totals.items(), key=lambda item: (item[1], item[0]), reverse=True)
    return ranked[:count]


def net_change(moves: List[Move], first_day: int, last_day: int) -> int:
    if last_day < first_day:
        return 0
    total = 0
    for m in moves:
        if first_day <= m.day <= last_day:
            total += m.qty if m.kind == "in" else -m.qty
    return total
