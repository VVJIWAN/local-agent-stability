"""Parse slot definitions from compact text records."""

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Slot:
    slot_id: str
    start_min: int
    end_min: int
    priority: int = 0


def parse_hhmm(value: str) -> int:
    text = value.strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"invalid time: {value!r}")
    hour = int(parts[0])
    minute = int(parts[1])
    if hour < 0 or hour > 24 or minute < 0 or minute >= 60:
        raise ValueError(f"time out of range: {value!r}")
    if hour == 24 and minute > 0:
        raise ValueError(f"time out of range: {value!r}")
    return hour * 60 + minute


def parse_slots(raw_lines: List[str]) -> List[Slot]:
    """Parse lines of the form 'id,HH:MM-HH:MM[,priority]'."""
    slots: List[Slot] = []
    seen_ids = set()
    for raw in raw_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split(",")]
        if len(fields) not in (2, 3):
            raise ValueError(f"malformed record: {raw!r}")
        slot_id = fields[0]
        if not slot_id:
            raise ValueError(f"empty slot id: {raw!r}")
        if slot_id in seen_ids:
            continue
        span = fields[1].split("-")
        if len(span) != 2:
            raise ValueError(f"invalid span: {fields[1]!r}")
        start_min = parse_hhmm(span[0])
        end_min = parse_hhmm(span[1])
        if end_min < start_min:
            raise ValueError(f"end before start: {raw!r}")
        priority = int(fields[2]) if len(fields) == 3 else 0
        seen_ids.add(slot_id)
        slots.append(Slot(slot_id=slot_id, start_min=start_min, end_min=end_min, priority=priority))
    return slots
