"""碎片优化：窗口内等长工作段置换的状压 DP（创新点）。

目标：在满足各片 deadline 与段长模板的前提下，最小化窗口（同一自由区间）
内相邻工作段的任务切换次数。仅"满段且等长"的工作段参与置换，每个位置的
起止时间不变；非满段、被跨段占用段与并入产生的超长段固定不动。
n > 12 退化为"同任务聚拢"贪心；任何候选若使窗口切换次数变差则保留原序。
"""
from __future__ import annotations

from .models import Task
from .scheduler import WorkSlot, count_switches, deadline_minutes

MAX_DP_SLOTS = 12


def _cost(slices, order):
    total = 0
    for a, b in zip(order, order[1:]):
        if slices[a][0] != slices[b][0]:
            total += 1
    return total


def _feasible(order, slices, ends, deadlines):
    return all(ends[pos] <= deadlines[slices[order[pos]][0]] for pos in range(len(order)))


def _greedy_group_order(slices):
    """同任务切片聚拢（按任务首次出现顺序）。"""
    first_seen, groups = [], {}
    for i, (task_id, _) in enumerate(slices):
        if task_id not in groups:
            groups[task_id] = []
            first_seen.append(task_id)
        groups[task_id].append(i)
    return [i for task_id in first_seen for i in groups[task_id]]


def _dp_order(slices, ends, deadlines):
    """状压 DP：dp[mask][last] = 已排切片集合与最后一片时的最小切换数。"""
    m = len(slices)
    if m <= 1:
        return list(range(m))
    inf = float("inf")
    dp = [[inf] * m for _ in range(1 << m)]
    parent = [[-1] * m for _ in range(1 << m)]
    for s in range(m):
        if ends[0] <= deadlines[slices[s][0]]:
            dp[1 << s][s] = 0
    for mask in range(1 << m):
        position = bin(mask).count("1")
        if position == 0 or position == m:
            continue
        for last in range(m):
            current = dp[mask][last]
            if current == inf:
                continue
            for s in range(m):
                if mask & (1 << s):
                    continue
                if ends[position] > deadlines[slices[s][0]]:
                    continue
                cost = current + (0 if slices[s][0] == slices[last][0] else 1)
                new_mask = mask | (1 << s)
                if cost < dp[new_mask][s]:
                    dp[new_mask][s] = cost
                    parent[new_mask][s] = last
    full = (1 << m) - 1
    best_last = min(range(m), key=lambda s: dp[full][s])
    if dp[full][best_last] == inf:
        return list(range(m))
    order = []
    mask, last = full, best_last
    while last != -1:
        order.append(last)
        previous = parent[mask][last]
        mask ^= 1 << last
        last = previous
    return list(reversed(order))


def _best_order(slices, ends, deadlines):
    m = len(slices)
    original = list(range(m))
    if m <= 1 or not _feasible(original, slices, ends, deadlines):
        return original
    candidate = _greedy_group_order(slices) if m > MAX_DP_SLOTS else _dp_order(slices, ends, deadlines)
    if not _feasible(candidate, slices, ends, deadlines):
        return original
    if _cost(slices, candidate) <= _cost(slices, original):
        return candidate
    return original


def optimize_placement(slots, tasks, start_date):
    """返回重排后的工作段副本（与入参一一对应），仅置换等长满段。"""
    deadlines = {t.id: deadline_minutes(t, start_date) for t in tasks}
    result = [WorkSlot(s.day, s.interval, s.start, s.end, s.task_id, s.minutes, s.blocked) for s in slots]

    windows: dict[tuple[int, int], list[int]] = {}
    for i, slot in enumerate(slots):
        windows.setdefault((slot.day, slot.interval), []).append(i)

    for idxs in windows.values():
        idxs.sort(key=lambda i: slots[i].start)
        snapshot = [(i, slots[i].task_id, slots[i].minutes) for i in idxs]
        before = count_switches([slots[i] for i in idxs])

        by_length: dict[int, list[int]] = {}
        for i in idxs:
            slot = slots[i]
            if slot.task_id is not None and not slot.blocked and slot.minutes == slot.end - slot.start:
                by_length.setdefault(slot.end - slot.start, []).append(i)
        for positions in by_length.values():
            if len(positions) < 2:
                continue
            slices = [(slots[i].task_id, slots[i].minutes) for i in positions]
            ends = [slots[i].end for i in positions]
            order = _best_order(slices, ends, deadlines)
            for pos_index, slice_index in enumerate(order):
                target = result[positions[pos_index]]
                target.task_id, target.minutes = slices[slice_index]

        if count_switches([result[i] for i in idxs]) > before:  # 与相邻固定段的边界切换也须不变差
            for i, task_id, minutes in snapshot:
                result[i].task_id = task_id
                result[i].minutes = minutes

    # 三重守恒断言（生产路径保留）：位置不变 / 每窗每任务分钟数不变 / 原满段仍为满段
    for i, slot in enumerate(slots):
        assert result[i].start == slot.start and result[i].end == slot.end
        if slot.task_id is not None and not slot.blocked and slot.minutes == slot.end - slot.start:
            assert result[i].task_id is not None
            assert result[i].minutes == result[i].end - result[i].start
        elif slot.task_id is None:
            assert result[i].task_id is None
        else:
            assert (result[i].task_id, result[i].minutes) == (slot.task_id, slot.minutes)
    for idxs in windows.values():
        before_minutes: dict[str, int] = {}
        after_minutes: dict[str, int] = {}
        for i in idxs:
            if slots[i].task_id is not None:
                before_minutes[slots[i].task_id] = before_minutes.get(slots[i].task_id, 0) + slots[i].minutes
            if result[i].task_id is not None:
                after_minutes[result[i].task_id] = after_minutes.get(result[i].task_id, 0) + result[i].minutes
        assert before_minutes == after_minutes, "窗口内各任务分钟数须逐项守恒"
    return result
