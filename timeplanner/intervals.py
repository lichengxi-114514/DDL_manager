"""时间区间运算与工作段切分。

所有区间均为左闭右开的整数分钟区间 (start, end)。
"""
from __future__ import annotations

Interval = tuple[int, int]


def merge_intervals(intervals) -> list[Interval]:
    """排序并合并重叠或相邻的区间。"""
    ordered = sorted((s, e) for s, e in intervals if s < e)
    merged: list[Interval] = []
    for s, e in ordered:
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def subtract_intervals(base: Interval, blocks) -> list[Interval]:
    """从 base 区间中扣除 blocks，返回剩余的自由区间（已排序）。"""
    start, end = base
    if start >= end:
        return []
    free: list[Interval] = []
    cursor = start
    for block_start, block_end in merge_intervals(blocks):
        if block_end <= cursor:
            continue
        if block_start >= end:
            break
        if block_start > cursor:
            free.append((cursor, block_start))
        cursor = max(cursor, block_end)
        if cursor >= end:
            break
    if cursor < end:
        free.append((cursor, end))
    return free


def segment_free_interval(
    start: int,
    end: int,
    session_len: int,
    break_min: int,
    min_chunk: int,
) -> tuple[list[Interval], int]:
    """按段模板把自由区间切成工作段，返回 (工作段列表, 未成段余量分钟)。

    规则：反复取 min(session_len, 剩余)，段间留 break_min；
    末段剩余 < min_chunk 时，连同其前休息并入前一段、前一段连续延长
    （保证不因切段丢弃时间造成虚假滑档）；整个区间不足 min_chunk 时不可成段。
    """
    slots: list[Interval] = []
    if start >= end:
        return slots, 0
    pos = start
    while pos < end:
        remaining = end - pos
        if remaining < min_chunk:
            if slots:
                slots[-1] = (slots[-1][0], end)
                break
            return [], remaining
        take = min(session_len, remaining)
        slots.append((pos, pos + take))
        pos += take + break_min
    work = sum(e - s for s, e in slots)
    gaps = sum(slots[i + 1][0] - slots[i][1] for i in range(len(slots) - 1))
    leftover = (end - start) - work - gaps
    return slots, leftover
