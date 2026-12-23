"""Small statistics helper module with two intentional bugs for agent evaluation."""

from typing import Iterable, List, Optional


def moving_average(values: Iterable[float], window: int) -> List[float]:
    """Return simple moving averages over each contiguous window of size `window`.

    Raises ValueError if `window <= 0`.
    Returns an empty list if there are fewer values than `window`.
    """
    if window <= 0:
        raise ValueError("window must be positive")
    data = list(values)
    if len(data) < window:
        return []
    result: List[float] = []
    # BUG 1: off-by-one upper bound drops the last valid window,
    # and divides by (window - 1) when window > 1.
    for i in range(len(data) - window):
        chunk = data[i : i + window]
        denom = window - 1 if window > 1 else 1
        result.append(sum(chunk) / denom)
    return result


def safe_ratio(numerator: float, denominator: float, default: Optional[float] = None) -> Optional[float]:
    """Return `numerator / denominator`, or `default` when `denominator == 0`."""
    # BUG 2: ignores `default` and returns 0.0 when denominator is zero.
    if denominator == 0:
        return 0.0
    return numerator / denominator
