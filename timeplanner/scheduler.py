"""分层 EDF 贪心调度器：可行性检查、任务分配与滑档估计。

模型要点：
- 工作段（slot）是分配的原子单位，每段至多承载一个任务切片（段独占）；
  任务完成、deadline 截断或每日上限截断可能只用掉段的一部分，余量记 idle。
- 任务可跨段、跨天；每个切片结束不晚于该任务 deadline；每日占用按"任务分钟"累计。
- 可行性检查与滑档估计复用同一分配器：前者纯 EDF 顺序，后者 cap=∞。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time

from .intervals import Interval, merge_intervals
from .models import Task

INF_CAP = 10**9


@dataclass
class WorkSlot:
    day: int
    interval: int  # 所属自由区间编号（切换统计用）
    start: int  # 全局分钟
    end: int
    task_id: str | None = None
    minutes: int = 0
    blocked: bool = False  # 被不可拆分任务跨段占用


@dataclass(frozen=True)
class FreeSpan:
    day: int
    interval: int
    start: int
    end: int


@dataclass
class Chunk:
    task_id: str
    day: int
    start: int
    end: int


@dataclass
class Allocation:
    chunks: list[Chunk] = field(default_factory=list)
    per_task_minutes: dict[str, int] = field(default_factory=dict)
    day_used: dict[int, int] = field(default_factory=dict)
    unfinished: dict[str, int] = field(default_factory=dict)
    slots: list[WorkSlot] = field(default_factory=list)


def deadline_minutes(task: Task, start_date: date) -> int:
    anchor = datetime.combine(start_date, time.min)
    return int((task.deadline - anchor).total_seconds() // 60)


def _order(tasks: list[Task], priority: str) -> list[int]:
    indices = list(range(len(tasks)))
    if priority == "edf":
        indices.sort(key=lambda i: (tasks[i].deadline, i))
    else:  # layered：重要性优先，组内 EDF
        indices.sort(key=lambda i: (-tasks[i].importance, tasks[i].deadline, i))
    return indices


def _earliest_gap(spans: list[Interval], start: int, limit: int, duration: int) -> int | None:
    """在 [start, limit] 内找最早可容纳 duration 的空隙，返回起点。"""
    cursor = start
    for span_start, span_end in merge_intervals(spans):
        if span_end <= cursor:
            continue
        if span_start - cursor >= duration:
            break
        cursor = max(cursor, span_end)
        if cursor > limit:
            return None
    if cursor + duration <= limit:
        return cursor
    return None


def allocate(
    slots,
    free_spans,
    tasks: list[Task],
    daily_cap: int,
    start_date: date,
    priority: str = "layered",
) -> Allocation:
    work_slots = [WorkSlot(s.day, s.interval, s.start, s.end) for s in slots]
    result = Allocation(per_task_minutes={t.id: 0 for t in tasks})
    day_used: dict[int, int] = {}
    stopped_days: set[int] = set()
    occupied: dict[int, list[Interval]] = {}

    for index in _order(tasks, priority):
        task = tasks[index]
        remaining = task.duration_min
        limit = deadline_minutes(task, start_date)

        if task.splittable:
            for slot in work_slots:
                if remaining == 0:
                    break
                if slot.task_id is not None or slot.blocked:
                    continue
                if slot.day in stopped_days:
                    continue
                if slot.start >= limit:
                    break
                span = min(slot.end, limit) - slot.start
                if span <= 0:
                    continue
                cap_left = daily_cap - day_used.get(slot.day, 0)
                if cap_left <= 0:
                    stopped_days.add(slot.day)
                    continue
                chunk = min(span, remaining, cap_left)
                is_final = chunk == remaining
                if not is_final and chunk < task.min_chunk_min:
                    if cap_left < task.min_chunk_min and cap_left <= span:
                        stopped_days.add(slot.day)
                    continue
                slot.task_id = task.id
                slot.minutes = chunk
                result.chunks.append(Chunk(task.id, slot.day, slot.start, slot.start + chunk))
                occupied.setdefault(slot.day, []).append((slot.start, slot.start + chunk))
                used = day_used.get(slot.day, 0) + chunk
                day_used[slot.day] = used
                result.per_task_minutes[task.id] += chunk
                remaining -= chunk
                if used >= daily_cap:
                    stopped_days.add(slot.day)
        else:
            for free in free_spans:
                if free.day in stopped_days:
                    continue
                if free.start >= limit:
                    break
                cap_left = daily_cap - day_used.get(free.day, 0)
                if cap_left < task.duration_min:
                    continue
                placed_at = _earliest_gap(
                    occupied.get(free.day, []), free.start, min(free.end, limit), task.duration_min
                )
                if placed_at is None:
                    continue
                end = placed_at + task.duration_min
                result.chunks.append(Chunk(task.id, free.day, placed_at, end))
                occupied.setdefault(free.day, []).append((placed_at, end))
                day_used[free.day] = day_used.get(free.day, 0) + task.duration_min
                result.per_task_minutes[task.id] += task.duration_min
                remaining = 0
                for slot in work_slots:
                    if slot.day == free.day and slot.start < end and slot.end > placed_at:
                        slot.blocked = True
                if day_used[free.day] >= daily_cap:
                    stopped_days.add(free.day)
                break

        result.unfinished[task.id] = remaining

    result.day_used = day_used
    result.slots = work_slots
    return result


def count_switches(slots) -> int:
    """统计相邻工作段"任务不同"的切换次数（仅同一自由区间内相邻计数）。"""
    ordered = sorted(slots, key=lambda s: (s.day, s.start))
    count = 0
    previous = None
    for slot in ordered:
        if slot.task_id is None or slot.blocked:
            previous = None
            continue
        if previous is not None and previous.interval == slot.interval and slot.task_id != previous.task_id:
            count += 1
        previous = slot
    return count


def feasibility_check(slots, free_spans, tasks, daily_cap, start_date) -> dict:
    """纯 EDF 分配：能全部排完即可行（构造性证明）；排不完只说明"按 EDF 策略排不下"。"""
    allocation = allocate(slots, free_spans, tasks, daily_cap, start_date, priority="edf")
    unfinished = {tid: minutes for tid, minutes in allocation.unfinished.items() if minutes > 0}
    return {"ok": not unfinished, "unfinished": unfinished}


def edf_earliest_completion(slots, free_spans, tasks, start_date) -> dict:
    """cap=∞ 的 EDF 分配，返回各任务"最早完成"分钟数；窗口内排不完则为 None。"""
    allocation = allocate(slots, free_spans, tasks, INF_CAP, start_date, priority="edf")
    last_end: dict[str, int] = {}
    for chunk in allocation.chunks:
        last_end[chunk.task_id] = max(last_end.get(chunk.task_id, 0), chunk.end)
    estimates: dict[str, int | None] = {}
    for task in tasks:
        if allocation.unfinished.get(task.id, 0) > 0:
            estimates[task.id] = None
        else:
            estimates[task.id] = last_end.get(task.id)
    return estimates
