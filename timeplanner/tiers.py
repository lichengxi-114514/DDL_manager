"""三档参数、周计划流水线编排与指标计算。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .intervals import segment_free_interval, subtract_intervals
from .models import MINUTE_ALIGN, State
from .optimizer import optimize_placement
from .scheduler import (
    Chunk,
    FreeSpan,
    WorkSlot,
    allocate,
    count_switches,
    deadline_minutes,
    edf_earliest_completion,
    feasibility_check,
)

SEGMENT_MIN_CHUNK = 30
FLEX_MEAL_SHIFT_MAX = 60  # 灵活就餐：单餐最大平移幅度（分钟）

MEAL_NOTE_BLOCKED = "无法避让"


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def resolve_meals(habits, day_events, optional_habits) -> list[dict]:
    """确定某一天三餐的实际位置（按名义时间顺序）。

    灵活就餐开启时：名义时段与当日固定日程（或该档保留的可选习惯）冲突的餐块，
    保持时长不变，在 ±FLEX_MEAL_SHIFT_MAX 分钟内寻找最近的无冲突起点
    （5 分钟步进、等距优先推后），且不得移出 [起床, 当日就寝截止]、不得压到
    其他餐块；找不到位置则保留原时间并标注「无法避让」。
    """
    placements = [{"title": m.name, "start": m.start, "end": m.end, "note": None} for m in habits.meals]
    if not habits.flexible_meals:
        return placements
    base_obstacles = [(e.start, e.end) for e in day_events] + [(h.start, h.end) for h in optional_habits]
    for i, meal in enumerate(habits.meals):
        duration = meal.end - meal.start
        others = [(p["start"], p["end"]) for j, p in enumerate(placements) if j != i]
        obstacles = base_obstacles + others
        if not any(_overlaps(meal.start, meal.end, s, e) for s, e in obstacles):
            continue
        placed = None
        for shift in range(MINUTE_ALIGN, FLEX_MEAL_SHIFT_MAX + 1, MINUTE_ALIGN):
            for candidate in (meal.start + shift, meal.start - shift):  # 等距时优先推后
                if candidate < habits.wake or candidate + duration > habits.bed_same_day:
                    continue
                if any(_overlaps(candidate, candidate + duration, s, e) for s, e in obstacles):
                    continue
                placed = (candidate, shift, candidate > meal.start)
                break
            if placed:
                break
        if placed is None:
            placements[i]["note"] = MEAL_NOTE_BLOCKED
            continue
        start, shift, later = placed
        placements[i]["start"] = start
        placements[i]["end"] = start + duration
        placements[i]["note"] = f"{'推后' if later else '提前'} {shift} 分钟"
    return placements


@dataclass(frozen=True)
class TierParams:
    name: str
    daily_cap: int
    session_len: int
    break_min: int
    min_importance: int
    optional_habits: str  # "keep" | "skip"


DEFAULT_TIERS = (
    TierParams("轻松", 240, 90, 20, 3, "keep"),
    TierParams("标准", 360, 60, 10, 1, "keep"),
    TierParams("冲刺", 540, 50, 5, 1, "skip"),
)


@dataclass
class DayPlan:
    day: int
    date: date
    weekday: int
    window: tuple[int, int]
    occupied: list[dict]
    free: list[tuple[int, int]]
    free_total: int
    breaks: int
    leftover: int
    slots: list[WorkSlot] = field(default_factory=list)


def build_week(state: State, start_date: date, tier: TierParams, days: int = 7):
    """展开 7 天：固定日程/餐食/习惯占用 → 自由区间 → 按档位模板切工作段。"""
    habits = state.habits
    day_plans: list[DayPlan] = []
    all_slots: list[WorkSlot] = []
    all_spans: list[FreeSpan] = []
    interval_counter = 0

    for d in range(days):
        origin = d * 1440
        current = start_date + timedelta(days=d)
        weekday = current.weekday()
        window = (origin + habits.wake, origin + habits.bed)

        occupied: list[dict] = []
        events_today = [event for event in state.events if weekday in event.weekdays]
        kept_optional = habits.optional_habits if tier.optional_habits == "keep" else ()
        for event in events_today:
            occupied.append({"kind": "event", "title": event.title, "start": event.start, "end": event.end})
        for meal in resolve_meals(habits, events_today, kept_optional):
            occupied.append({
                "kind": "meal",
                "title": meal["title"],
                "start": meal["start"],
                "end": meal["end"],
                "note": meal["note"],
            })
        for habit in kept_optional:
            occupied.append({"kind": "habit", "title": habit.name, "start": habit.start, "end": habit.end})

        occupied_global = [(origin + b["start"], origin + b["end"]) for b in occupied]
        free = subtract_intervals(window, occupied_global)

        day_slots: list[WorkSlot] = []
        free_total = sum(e - s for s, e in free)
        slots_total = 0
        leftover_sum = 0
        for fs, fe in free:
            interval_counter += 1
            slots, leftover = segment_free_interval(fs, fe, tier.session_len, tier.break_min, SEGMENT_MIN_CHUNK)
            leftover_sum += leftover
            for s, e in slots:
                day_slots.append(WorkSlot(day=d, interval=interval_counter, start=s, end=e))
                slots_total += e - s
            all_spans.append(FreeSpan(day=d, interval=interval_counter, start=fs, end=fe))

        for slot in day_slots:  # §3.4 规则 2：生成时段不得越界（断言而非裁剪）
            assert window[0] <= slot.start < slot.end <= window[1]
        all_slots.extend(day_slots)
        day_plans.append(
            DayPlan(
                day=d,
                date=current,
                weekday=weekday,
                window=window,
                occupied=occupied,
                free=free,
                free_total=free_total,
                breaks=free_total - slots_total - leftover_sum,
                leftover=leftover_sum,
                slots=day_slots,
            )
        )

    all_slots.sort(key=lambda s: (s.day, s.start))
    return day_plans, all_slots, all_spans


def _format_minutes(anchor: date, minutes: int) -> str:
    return (datetime.combine(anchor, time.min) + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")


def plan_week(state: State, start_date: date, days: int = 7, tiers=DEFAULT_TIERS) -> dict:
    horizon_end = (days - 1) * 1440 + state.habits.bed
    deadlines = {t.id: deadline_minutes(t, start_date) for t in state.tasks}
    by_id = {t.id: t for t in state.tasks}

    tier_results = []
    for tier in tiers:
        day_plans, slots, spans = build_week(state, start_date, tier, days)

        excluded, expired, in_window, outside = [], [], [], []
        for task in state.tasks:
            if task.importance < tier.min_importance:
                excluded.append(task)
            elif deadlines[task.id] <= 0:
                expired.append(task)
            elif deadlines[task.id] > horizon_end:
                outside.append(task)
            else:
                in_window.append(task)

        pool = in_window + outside
        allocation = allocate(slots, spans, pool, tier.daily_cap, start_date)
        optimized = optimize_placement(allocation.slots, pool, start_date)
        chunks = [
            Chunk(s.task_id, s.day, s.start, s.start + s.minutes)
            for s in optimized
            if s.task_id is not None
        ] + [c for c in allocation.chunks if not by_id[c.task_id].splittable]

        in_window_all = [t for t in state.tasks if 0 < deadlines[t.id] <= horizon_end]
        feasibility = feasibility_check(slots, spans, in_window_all, tier.daily_cap, start_date)

        sliding_pool = [t for t in pool if allocation.unfinished.get(t.id, 0) > 0]
        estimates = (
            edf_earliest_completion(slots, spans, pool, start_date) if sliding_pool else {}
        )

        task_rows = []
        sliding_in_tier = []
        for task in state.tasks:
            scheduled = allocation.per_task_minutes.get(task.id, 0)
            row = {
                "id": task.id,
                "title": task.title,
                "importance": task.importance,
                "duration_min": task.duration_min,
                "scheduled_min": scheduled,
                "gap_min": 0,
                "est_completion": None,
                "status": "完成",
                "note": None,
            }
            if task in excluded:
                row["status"] = "未纳入"
                row["note"] = "重要性低于档位门槛"
            elif task in expired:
                row["status"] = "滑档"
                row["gap_min"] = task.duration_min
                row["note"] = "DDL 已过期"
                sliding_in_tier.append(row)
            elif task in outside:
                row["status"] = "窗口外"
                row["note"] = "DDL 超出 7 天窗口，不参与完成率"
            elif scheduled >= task.duration_min:
                row["status"] = "完成"
            else:
                row["status"] = "滑档"
                row["gap_min"] = task.duration_min - scheduled
                est = estimates.get(task.id)
                if est is None:
                    row["note"] = "全速（cap=∞）在窗口内也排不完"
                else:
                    row["est_completion"] = {"at": _format_minutes(start_date, est), "minutes": est}
                    if est > deadlines[task.id]:
                        row["note"] = "即使全速也晚于 DDL"
                sliding_in_tier.append(row)
            task_rows.append(row)

        day_rows = []
        for plan in day_plans:
            blocks = [
                {
                    "kind": b["kind"],
                    "title": b["title"],
                    "start_min": b["start"],
                    "end_min": b["end"],
                    "note": b.get("note"),
                }
                for b in plan.occupied
            ]
            for chunk in chunks:
                if chunk.day != plan.day:
                    continue
                rel_start = chunk.start - plan.day * 1440
                rel_end = chunk.end - plan.day * 1440
                task = by_id[chunk.task_id]
                blocks.append(
                    {
                        "kind": "task",
                        "task_id": task.id,
                        "title": task.title,
                        "importance": task.importance,
                        "start_min": rel_start,
                        "end_min": rel_end,
                        "note": "跨日" if rel_end > 1440 else None,
                    }
                )
            blocks.sort(key=lambda b: b["start_min"])
            focus = allocation.day_used.get(plan.day, 0)
            day_rows.append(
                {
                    "date": plan.date.isoformat(),
                    "weekday": plan.weekday,
                    "window": {"start_min": state.habits.wake, "end_min": state.habits.bed},
                    "blocks": blocks,
                    "focus_min": focus,
                    "idle_min": plan.free_total - plan.breaks - focus,
                }
            )

        denominator = sum(t.duration_min for t in in_window)
        numerator = sum(min(allocation.per_task_minutes.get(t.id, 0), t.duration_min) for t in in_window)
        completion_rate = round(numerator / denominator, 4) if denominator else None

        warnings = []
        if sliding_in_tier:
            warnings.append(
                {
                    "code": "sliding",
                    "message": f"{tier.name}档下 {len(sliding_in_tier)} 个窗口内 DDL 无法按期完成",
                }
            )
        if outside:
            warnings.append(
                {
                    "code": "outside_window",
                    "message": f"{len(outside)} 个 DDL 超出 7 天窗口，不参与本窗口完成率",
                }
            )
        blocked_meals = sum(
            1
            for plan in day_plans
            for b in plan.occupied
            if b["kind"] == "meal" and b.get("note") == MEAL_NOTE_BLOCKED
        )
        if blocked_meals:
            warnings.append(
                {
                    "code": "meal_conflict",
                    "message": f"{blocked_meals} 餐次与日程冲突且 ±{FLEX_MEAL_SHIFT_MAX} 分钟内无法避让，仍按原时间就餐",
                }
            )

        tier_results.append(
            {
                "name": tier.name,
                "params": {
                    "daily_cap_min": tier.daily_cap,
                    "session_len_min": tier.session_len,
                    "break_min": tier.break_min,
                    "min_importance": tier.min_importance,
                    "optional_habits": tier.optional_habits,
                    "flexible_meals": state.habits.flexible_meals,
                },
                "days": day_rows,
                "metrics": {
                    "focus_min": sum(allocation.day_used.values()),
                    "idle_min": sum(r["idle_min"] for r in day_rows),
                    "completion_rate": completion_rate,
                    "switches_before": count_switches(allocation.slots),
                    "switches_after": count_switches(optimized),
                },
                "tasks": task_rows,
                "feasibility": {
                    "ok": feasibility["ok"],
                    "message": "EDF 可行性检查：全部窗口内任务可排完"
                    if feasibility["ok"]
                    else f"按 EDF 策略排不下 {len(feasibility['unfinished'])} 个任务（保守判断，不代表一定不可行）",
                },
                "warnings": warnings,
            }
        )

    return {"start_date": start_date.isoformat(), "horizon_days": days, "tiers": tier_results}
