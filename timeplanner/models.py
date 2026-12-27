"""数据模型与输入校验。

时间统一用"当日分钟数"整数表示（0–1440，5 分钟对齐）；
跨午夜就寝（bed < wake）在内部加 1440，如 00:30 → 1470。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

MINUTE_ALIGN = 5
MAX_EVENTS = 200
MAX_TASKS = 200
MEAL_COUNT = 3
DEFAULT_MIN_CHUNK = 30

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")
_DEADLINE_FMT = "%Y-%m-%d %H:%M"


class ValidationError(Exception):
    """输入校验失败，携带字段级错误列表。"""

    def __init__(self, fields: list[dict]):
        self.fields = fields
        super().__init__("; ".join(f"{f['field']}: {f['message']}" for f in fields))


@dataclass(frozen=True)
class MealBlock:
    name: str
    start: int
    end: int


@dataclass(frozen=True)
class OptionalHabit:
    name: str
    start: int
    end: int
    optional: bool = True


@dataclass(frozen=True)
class Habits:
    wake: int
    bed: int  # 就寝（可 >1440 表示跨午夜）
    meals: tuple[MealBlock, ...]
    optional_habits: tuple[OptionalHabit, ...]
    flexible_meals: bool = False  # 灵活就餐：冲突时三餐可在 ±60 分钟内就近平移

    @property
    def bed_same_day(self) -> int:
        """就寝在当日日历内的截止分钟（用于与同日日程做睡眠相交校验）。"""
        return min(self.bed, 1440)


@dataclass(frozen=True)
class FixedEvent:
    id: str
    title: str
    weekdays: tuple[int, ...]  # 0=周一 … 6=周日
    start: int
    end: int


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    deadline: datetime
    duration_min: int
    importance: int  # 1–5，5 最高
    splittable: bool = True
    min_chunk_min: int = DEFAULT_MIN_CHUNK


@dataclass(frozen=True)
class State:
    habits: Habits
    events: tuple[FixedEvent, ...]
    tasks: tuple[Task, ...]


def parse_hhmm(value, field: str, errors: list[dict]) -> int | None:
    """解析 'HH:MM' 为分钟数；非法时记录错误并返回 None。"""
    if not isinstance(value, str):
        errors.append({"field": field, "message": "时间必须是 'HH:MM' 字符串"})
        return None
    match = _HHMM_RE.match(value.strip())
    if not match:
        errors.append({"field": field, "message": f"时间格式应为 HH:MM，收到 {value!r}"})
        return None
    total = int(match.group(1)) * 60 + int(match.group(2))
    if not 0 <= total < 1440:
        errors.append({"field": field, "message": f"时间须在 00:00–23:59 内，收到 {value!r}"})
        return None
    if total % MINUTE_ALIGN:
        errors.append({"field": field, "message": f"时间须按 5 分钟对齐，收到 {value!r}"})
        return None
    return total


def format_hhmm(minute: int) -> str:
    """把计划时间轴上的分钟数格式化为 HH:MM；≥1440 视为跨日，加"次日"前缀。"""
    day, rest = divmod(minute, 1440)
    text = f"{rest // 60:02d}:{rest % 60:02d}"
    return f"次日 {text}" if day else text


def empty_state() -> dict:
    """返回可通过校验的空骨架状态（无日程、无任务、默认作息）。"""
    return {
        "habits": {
            "wake": "07:30",
            "bed": "23:30",
            "meals": [
                {"name": "早餐", "start": "07:30", "end": "08:00"},
                {"name": "午餐", "start": "12:00", "end": "13:00"},
                {"name": "晚餐", "start": "18:00", "end": "19:00"},
            ],
            "optional_habits": [],
            "flexible_meals": False,
        },
        "events": [],
        "tasks": [],
    }


def parse_state(raw) -> State:
    """校验并转换原始 JSON 状态为内部模型；发现问题抛 ValidationError。"""
    if not isinstance(raw, dict):
        raise ValidationError([{"field": "(root)", "message": "状态必须是 JSON 对象"}])

    errors: list[dict] = []
    habits = _parse_habits(raw.get("habits"), errors)
    habits_valid = not any(f["field"].startswith("habits") for f in errors)
    wake = habits.wake if habits_valid else None
    bed_same_day = habits.bed_same_day if habits_valid else None
    events = _parse_events(raw.get("events", []), wake, bed_same_day, errors)
    tasks = _parse_tasks(raw.get("tasks", []), errors)
    if errors:
        raise ValidationError(errors)
    return State(habits=habits, events=events, tasks=tasks)


def _check_awake(start: int, end: int, wake, bed_same_day, label: str, errors: list[dict]) -> None:
    """固定块（日程/餐食/习惯）必须整体落在活动窗口内，不得与睡眠相交。"""
    if wake is None or bed_same_day is None:
        return
    if start < wake or end > bed_same_day:
        errors.append({
            "field": label,
            "message": "与睡眠时段相交（须整体位于起床至就寝之间），请调整作息或时间",
        })


def _parse_block(item, base: str, errors: list[dict]):
    """解析 {name,start,end} 块；字段非法返回 None。"""
    if not isinstance(item, dict):
        errors.append({"field": base, "message": "条目必须是对象"})
        return None
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append({"field": f"{base}.name", "message": "名称不能为空"})
        name = None
    start = parse_hhmm(item.get("start"), f"{base}.start", errors)
    end = parse_hhmm(item.get("end"), f"{base}.end", errors)
    if start is not None and end is not None and start >= end:
        errors.append({"field": f"{base}.end", "message": "结束时间须晚于开始时间"})
        return None
    if name is None or start is None or end is None:
        return None
    return name, start, end


def _parse_habits(raw, errors: list[dict]) -> Habits:
    fallback = Habits(wake=450, bed=1410, meals=(), optional_habits=())
    if not isinstance(raw, dict):
        errors.append({"field": "habits", "message": "缺少作息习惯配置"})
        return fallback

    wake = parse_hhmm(raw.get("wake"), "habits.wake", errors)
    bed_same = parse_hhmm(raw.get("bed"), "habits.bed", errors)
    bed = None
    if wake is not None and bed_same is not None:
        if bed_same == wake:
            errors.append({"field": "habits.bed", "message": "就寝时间不能等于起床时间"})
        else:
            bed = bed_same + 1440 if bed_same < wake else bed_same
    bed_same_day = min(bed, 1440) if bed is not None else None

    meals: list[MealBlock] = []
    raw_meals = raw.get("meals")
    if not isinstance(raw_meals, list) or len(raw_meals) != MEAL_COUNT:
        errors.append({"field": "habits.meals", "message": f"三餐固定为 {MEAL_COUNT} 条"})
    else:
        for i, item in enumerate(raw_meals):
            parsed = _parse_block(item, f"habits.meals[{i}]", errors)
            if parsed is None:
                continue
            name, start, end = parsed
            _check_awake(start, end, wake, bed_same_day, f"habits.meals[{i}]", errors)
            meals.append(MealBlock(name=name, start=start, end=end))

    optional: list[OptionalHabit] = []
    raw_optional = raw.get("optional_habits", [])
    if not isinstance(raw_optional, list):
        errors.append({"field": "habits.optional_habits", "message": "optional_habits 必须是列表"})
    else:
        for i, item in enumerate(raw_optional):
            parsed = _parse_block(item, f"habits.optional_habits[{i}]", errors)
            if parsed is None:
                continue
            name, start, end = parsed
            _check_awake(start, end, wake, bed_same_day, f"habits.optional_habits[{i}]", errors)
            optional.append(OptionalHabit(name=name, start=start, end=end))

    flexible = raw.get("flexible_meals", False)
    if not isinstance(flexible, bool):
        errors.append({"field": "habits.flexible_meals", "message": "flexible_meals 须为布尔值"})
        flexible = False

    if wake is None or bed is None:
        return fallback
    return Habits(
        wake=wake,
        bed=bed,
        meals=tuple(meals),
        optional_habits=tuple(optional),
        flexible_meals=flexible,
    )


def _parse_events(raw_events, wake, bed_same_day, errors: list[dict]) -> tuple[FixedEvent, ...]:
    if not isinstance(raw_events, list):
        errors.append({"field": "events", "message": "events 必须是列表"})
        return ()
    if len(raw_events) > MAX_EVENTS:
        errors.append({"field": "events", "message": f"固定日程不得超过 {MAX_EVENTS} 条"})
    seen: set[str] = set()
    result: list[FixedEvent] = []
    for i, item in enumerate(raw_events):
        base = f"events[{i}]"
        if not isinstance(item, dict):
            errors.append({"field": base, "message": "条目必须是对象"})
            continue
        event_id = item.get("id")
        if not isinstance(event_id, str) or not event_id.strip():
            errors.append({"field": f"{base}.id", "message": "id 必须是非空字符串"})
            event_id = None
        elif event_id in seen:
            errors.append({"field": f"{base}.id", "message": f"id {event_id!r} 重复"})
        else:
            seen.add(event_id)
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append({"field": f"{base}.title", "message": "标题不能为空"})
            title = None
        weekdays = item.get("weekdays")
        valid_weekdays = None
        if not isinstance(weekdays, list) or not weekdays:
            errors.append({"field": f"{base}.weekdays", "message": "weekdays 至少包含一天"})
        elif not all(isinstance(w, int) and not isinstance(w, bool) and 0 <= w <= 6 for w in weekdays):
            errors.append({"field": f"{base}.weekdays", "message": "weekdays 须为 0–6 的整数"})
        elif len(set(weekdays)) != len(weekdays):
            errors.append({"field": f"{base}.weekdays", "message": "weekdays 不得重复"})
        else:
            valid_weekdays = tuple(sorted(weekdays))
        start = parse_hhmm(item.get("start"), f"{base}.start", errors)
        end = parse_hhmm(item.get("end"), f"{base}.end", errors)
        if start is not None and end is not None and start >= end:
            errors.append({"field": f"{base}.end", "message": "结束时间须晚于开始时间（日程限当日内）"})
            start = end = None
        if start is not None and end is not None:
            _check_awake(start, end, wake, bed_same_day, base, errors)
        if None in (event_id, title, valid_weekdays, start, end):
            continue
        result.append(FixedEvent(id=event_id, title=title, weekdays=valid_weekdays, start=start, end=end))
    return tuple(result)


def _parse_tasks(raw_tasks, errors: list[dict]) -> tuple[Task, ...]:
    if not isinstance(raw_tasks, list):
        errors.append({"field": "tasks", "message": "tasks 必须是列表"})
        return ()
    if len(raw_tasks) > MAX_TASKS:
        errors.append({"field": "tasks", "message": f"DDL 任务不得超过 {MAX_TASKS} 条"})
    seen: set[str] = set()
    result: list[Task] = []
    for i, item in enumerate(raw_tasks):
        base = f"tasks[{i}]"
        if not isinstance(item, dict):
            errors.append({"field": base, "message": "条目必须是对象"})
            continue
        task_id = item.get("id")
        if not isinstance(task_id, str) or not task_id.strip():
            errors.append({"field": f"{base}.id", "message": "id 必须是非空字符串"})
            task_id = None
        elif task_id in seen:
            errors.append({"field": f"{base}.id", "message": f"id {task_id!r} 重复"})
        else:
            seen.add(task_id)
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append({"field": f"{base}.title", "message": "标题不能为空"})
            title = None

        deadline = None
        raw_deadline = item.get("deadline")
        if not isinstance(raw_deadline, str):
            errors.append({"field": f"{base}.deadline", "message": "deadline 须为 'YYYY-MM-DD HH:MM'"})
        else:
            try:
                deadline = datetime.strptime(raw_deadline, _DEADLINE_FMT)
            except ValueError:
                errors.append({"field": f"{base}.deadline", "message": f"deadline 格式应为 'YYYY-MM-DD HH:MM'，收到 {raw_deadline!r}"})
            else:
                if deadline.minute % MINUTE_ALIGN:
                    errors.append({"field": f"{base}.deadline", "message": "deadline 须按 5 分钟对齐"})
                    deadline = None

        duration = item.get("duration_min")
        if not isinstance(duration, int) or isinstance(duration, bool) or duration <= 0:
            errors.append({"field": f"{base}.duration_min", "message": "duration_min 须为正整数（分钟）"})
            duration = None
        elif duration % MINUTE_ALIGN:
            errors.append({"field": f"{base}.duration_min", "message": "duration_min 须按 5 分钟对齐"})
            duration = None

        importance = item.get("importance")
        if not isinstance(importance, int) or isinstance(importance, bool) or not 1 <= importance <= 5:
            errors.append({"field": f"{base}.importance", "message": "importance 须为 1–5 的整数"})
            importance = None

        splittable = item.get("splittable", True)
        if not isinstance(splittable, bool):
            errors.append({"field": f"{base}.splittable", "message": "splittable 须为布尔值"})
            splittable = None

        min_chunk = item.get("min_chunk_min", DEFAULT_MIN_CHUNK)
        if not isinstance(min_chunk, int) or isinstance(min_chunk, bool) or min_chunk < MINUTE_ALIGN:
            errors.append({"field": f"{base}.min_chunk_min", "message": f"min_chunk_min 须为 ≥{MINUTE_ALIGN} 的整数"})
            min_chunk = None
        elif min_chunk % MINUTE_ALIGN:
            errors.append({"field": f"{base}.min_chunk_min", "message": "min_chunk_min 须按 5 分钟对齐"})
            min_chunk = None

        if None in (task_id, title, deadline, duration, importance, splittable, min_chunk):
            continue
        result.append(Task(
            id=task_id,
            title=title,
            deadline=deadline,
            duration_min=duration,
            importance=importance,
            splittable=splittable,
            min_chunk_min=min_chunk,
        ))
    return tuple(result)
