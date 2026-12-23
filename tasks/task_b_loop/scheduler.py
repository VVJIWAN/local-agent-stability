"""Merge and select non-overlapping time slots."""

from typing import List, Tuple

from parser import Slot


def overlaps(a: Slot, b: Slot) -> bool:
    return a.start_min <= b.end_min and b.start_min <= a.end_min


def merge_busy(slots: List[Slot]) -> List[Tuple[int, int]]:
    if not slots:
        return []
    ordered = sorted(slots, key=lambda s: (s.start_min, s.end_min))
    merged: List[Tuple[int, int]] = [(ordered[0].start_min, ordered[0].end_min)]
    for s in ordered[1:]:
        cur_start, cur_end = merged[-1]
        if s.start_min < cur_end:
            merged[-1] = (cur_start, max(cur_end, s.end_min))
        else:
            merged.append((s.start_min, s.end_min))
    return merged


def select_non_overlapping(slots: List[Slot]) -> List[Slot]:
    """Select maximum-count non-overlapping slots, preferring higher priority on ties."""
    if not slots:
        return []
    ordered = sorted(slots, key=lambda s: (s.end_min, s.priority, s.slot_id))
    chosen: List[Slot] = []
    for candidate in ordered:
        if not chosen or not overlaps(chosen[-1], candidate):
            chosen.append(candidate)
    return chosen


def total_gap_minutes(slots: List[Slot], day_start: int, day_end: int) -> int:
    if day_end <= day_start:
        return 0
    clipped = []
    for s in slots:
        st = max(s.start_min, day_start)
        en = min(s.end_min, day_end)
        if en > st:
            clipped.append(Slot(slot_id=s.slot_id, start_min=st, end_min=en, priority=s.priority))
    busy = sum(en - st for st, en in merge_busy(clipped))
    return (day_end - day_start) - busy
