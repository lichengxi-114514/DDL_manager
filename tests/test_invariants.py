"""随机场景不变量测试：完整管线（校验 → 三档规划）的结构性质。

每个随机场景对三档分别断言五类不变量：
1. 任务块整体落在当日活动窗口内；
2. 任务块与固定块、任务块之间互不重叠；
3. 每日专注分钟不超过该档日上限；
4. 分钟守恒：任务块总时长 == 指标 focus_min == 各任务已排之和，
   且每个任务已排分钟 ≤ 预计时长、空余不为负；
5. 优化后切换次数不劣于优化前；完成率在 [0,1] 或 None。
"""
from __future__ import annotations

import random
import unittest
from datetime import date, timedelta

from timeplanner.models import parse_state
from timeplanner.tiers import plan_week

START = date(2026, 12, 14)  # 周一
SCENARIOS = 200


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _random_blocks(rng: random.Random, count: int, wake: int, bed_same: int, prefix: str):
    blocks = []
    for i in range(count):
        start = wake + rng.randrange(0, max(1, (bed_same - wake - 30) // 5)) * 5
        end = min(start + rng.choice([30, 45, 60, 90, 120]), bed_same, 1435)
        blocks.append({"name": f"{prefix}{i}", "start": _hhmm(start), "end": _hhmm(end)})
    return blocks


def random_case(rng: random.Random) -> dict:
    wake = rng.choice([390, 450, 510])
    bed_raw = rng.choice([1290, 1380, 30])  # 30 → 跨午夜 00:30
    bed_same = 1440 if bed_raw < wake else bed_raw
    habits = {
        "wake": _hhmm(wake),
        "bed": _hhmm(bed_raw),
        "meals": [
            {"name": "早餐", "start": _hhmm(wake), "end": _hhmm(wake + 30)},
            {"name": "午餐", "start": _hhmm(rng.randrange(700, 790, 10)), "end": _hhmm(rng.randrange(760, 850, 10))},
            {"name": "晚餐", "start": _hhmm(rng.randrange(1050, 1150, 10)), "end": _hhmm(rng.randrange(1110, 1210, 10))},
        ],
        "optional_habits": _random_blocks(rng, rng.randint(0, 2), wake, bed_same, "习惯"),
    }
    # 三餐起止需满足 start < end 且整体在活动窗口内
    for meal in habits["meals"]:
        if meal["end"] <= meal["start"]:
            meal["end"] = _hhmm(int(meal["start"][:2]) * 60 + int(meal["start"][3:]) + 40)

    events = []
    for i in range(rng.randint(0, 4)):
        start = wake + rng.randrange(0, max(1, (bed_same - wake - 30) // 5)) * 5
        end = min(start + rng.choice([30, 60, 90, 120]), bed_same, 1435)
        weekdays = sorted(rng.sample(range(7), rng.randint(1, 7)))
        events.append({
            "id": f"ev{i}",
            "title": f"日程{i}",
            "weekdays": weekdays,
            "start": _hhmm(start),
            "end": _hhmm(end),
        })

    tasks = []
    for i in range(rng.randint(0, 8)):
        offset = rng.choice([-1, 0, 1, 2, 3, 5, 7, 8, 10])
        day = START + timedelta(days=offset)
        minute = rng.randrange(420, 1440, 5)
        task = {
            "id": f"t{i}",
            "title": f"任务{i}",
            "deadline": f"{day.isoformat()} {_hhmm(minute)}",
            "duration_min": rng.randrange(30, 310, 30),
            "importance": rng.randint(1, 5),
            "splittable": rng.random() < 0.8,
            "min_chunk_min": rng.choice([15, 30, 45]),
        }
        tasks.append(task)

    return {"habits": habits, "events": events, "tasks": tasks}


def _overlaps(a: dict, b: dict) -> bool:
    return a["start_min"] < b["end_min"] and b["start_min"] < a["end_min"]


class RandomInvariantTest(unittest.TestCase):
    def test_five_invariants_across_scenarios(self):
        rng = random.Random(20261214)
        for case_index in range(SCENARIOS):
            raw = random_case(rng)
            state = parse_state(raw)
            plan = plan_week(state, START, days=7)
            self.assertEqual(len(plan["tiers"]), 3)
            for tier in plan["tiers"]:
                self._check_tier(case_index, tier)

    def test_flexible_meals_invariants(self):
        """灵活就餐开启：五类不变量照旧，且餐块时长守恒、对齐、不越出活动窗口。"""
        rng = random.Random(20261215)
        for case_index in range(SCENARIOS):
            raw = random_case(rng)
            raw["habits"]["flexible_meals"] = True
            state = parse_state(raw)
            nominal = {m.name: m.end - m.start for m in state.habits.meals}
            plan = plan_week(state, START, days=7)
            for tier in plan["tiers"]:
                tag = f"case {case_index} tier {tier['name']}"
                self.assertTrue(tier["params"]["flexible_meals"], tag)
                self._check_tier(case_index, tier)
                for day in tier["days"]:
                    win_start = day["window"]["start_min"]
                    meals = [b for b in day["blocks"] if b["kind"] == "meal"]
                    self.assertEqual(len(meals), 3, tag)
                    for meal in meals:
                        self.assertEqual(meal["start_min"] % 5, 0, tag)
                        self.assertEqual(meal["end_min"] - meal["start_min"], nominal[meal["title"]], tag)
                        self.assertGreaterEqual(meal["start_min"], win_start, tag)
                        self.assertLessEqual(meal["end_min"], 1440, tag)

    def _check_tier(self, case_index: int, tier: dict) -> None:
        tag = f"case {case_index} tier {tier['name']}"
        cap = tier["params"]["daily_cap_min"]
        focus_total = 0
        for day in tier["days"]:
            win_start = day["window"]["start_min"]
            win_end = day["window"]["end_min"]
            task_blocks = []
            fixed_blocks = []
            for block in day["blocks"]:
                self.assertLessEqual(block["start_min"], block["end_min"], tag)
                if block["kind"] == "task":
                    self.assertGreaterEqual(block["start_min"], win_start, tag)
                    self.assertLessEqual(block["end_min"], win_end, tag)
                    task_blocks.append(block)
                else:
                    fixed_blocks.append(block)
            for block in task_blocks:
                for fixed in fixed_blocks:
                    self.assertFalse(_overlaps(block, fixed), f"{tag}: 任务块与固定块重叠")
            ordered = sorted(task_blocks, key=lambda b: b["start_min"])
            for left, right in zip(ordered, ordered[1:]):
                self.assertFalse(_overlaps(left, right), f"{tag}: 任务块互相重叠")
            day_focus = sum(b["end_min"] - b["start_min"] for b in task_blocks)
            self.assertLessEqual(day_focus, cap, tag)
            self.assertEqual(day_focus, day["focus_min"], tag)
            self.assertGreaterEqual(day["idle_min"], 0, tag)
            focus_total += day_focus

        metrics = tier["metrics"]
        self.assertEqual(focus_total, metrics["focus_min"], tag)
        scheduled_total = sum(t["scheduled_min"] for t in tier["tasks"])
        self.assertEqual(scheduled_total, focus_total, tag)
        for task in tier["tasks"]:
            self.assertGreaterEqual(task["scheduled_min"], 0, tag)
            self.assertLessEqual(task["scheduled_min"], task["duration_min"], tag)
        self.assertLessEqual(metrics["switches_after"], metrics["switches_before"], tag)
        rate = metrics["completion_rate"]
        if rate is not None:
            self.assertGreaterEqual(rate, 0.0, tag)
            self.assertLessEqual(rate, 1.0, tag)


if __name__ == "__main__":
    unittest.main()
