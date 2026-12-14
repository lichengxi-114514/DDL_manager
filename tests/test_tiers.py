import unittest
from datetime import date

from timeplanner.models import empty_state, parse_state
from timeplanner.tiers import DEFAULT_TIERS, build_week, plan_week

START = date(2026, 12, 14)  # 周一

RELAXED, STANDARD, SPRINT = 0, 1, 2


def make_state(tasks=None, events=None, optional_habits=None, wake="07:30", bed="23:30"):
    raw = empty_state()
    raw["habits"]["wake"] = wake
    raw["habits"]["bed"] = bed
    if optional_habits:
        raw["habits"]["optional_habits"] = optional_habits
    raw["events"] = events or []
    raw["tasks"] = tasks or []
    return parse_state(raw)


def task_dict(tid, duration, importance=3, deadline="2026-12-16 23:55"):
    return {"id": tid, "title": tid, "deadline": deadline, "duration_min": duration, "importance": importance}


def row_of(tier_result, tid):
    return next(row for row in tier_result["tasks"] if row["id"] == tid)


class CompletionRateTests(unittest.TestCase):
    """§4.4 算例：A 4h/3★/第 0 天到期、B 3h/2★/第 2 天、C 2h/3★/第 9 天（窗口外）。"""

    def setUp(self):
        self.state = make_state(
            tasks=[
                task_dict("A", 240, importance=3, deadline="2026-12-14 11:20"),
                task_dict("B", 180, importance=2, deadline="2026-12-16 23:55"),
                task_dict("C", 120, importance=3, deadline="2026-12-23 23:55"),
            ]
        )
        self.plan = plan_week(self.state, START)

    def test_relaxed_denominator_excludes_low_and_outside(self):
        tier = self.plan["tiers"][RELAXED]
        # 分母只有 A 的 240 分钟；A 在 deadline 前排到 180 → 75%
        self.assertEqual(tier["metrics"]["completion_rate"], 0.75)
        a = row_of(tier, "A")
        self.assertEqual(a["status"], "滑档")
        self.assertEqual(a["scheduled_min"], 180)
        self.assertEqual(a["gap_min"], 60)
        self.assertEqual(row_of(tier, "B")["status"], "未纳入")
        self.assertEqual(row_of(tier, "B")["scheduled_min"], 0)
        c = row_of(tier, "C")
        self.assertEqual(c["status"], "窗口外")
        self.assertEqual(c["scheduled_min"], 120)  # 仍排窗口内部分，但不进分母
        self.assertIn("outside_window", [w["code"] for w in tier["warnings"]])

    def test_standard_denominator_includes_b(self):
        tier = self.plan["tiers"][STANDARD]
        # 分母 A+B = 420；已排 180 + 180 = 360 → 0.8571
        self.assertEqual(tier["metrics"]["completion_rate"], 0.8571)
        self.assertEqual(row_of(tier, "A")["status"], "滑档")
        self.assertEqual(row_of(tier, "B")["status"], "完成")
        self.assertEqual(row_of(tier, "C")["status"], "窗口外")

    def test_feasibility_message(self):
        tier = self.plan["tiers"][STANDARD]
        self.assertFalse(tier["feasibility"]["ok"])
        self.assertIn("按 EDF 策略排不下", tier["feasibility"]["message"])
        self.assertIn("sliding", [w["code"] for w in tier["warnings"]])


class TierDifferenceTests(unittest.TestCase):
    def test_optional_habit_skipped_in_sprint(self):
        state = make_state(optional_habits=[{"name": "运动", "start": "17:00", "end": "18:00"}])
        std_days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        sprint_days, _, _ = build_week(state, START, DEFAULT_TIERS[SPRINT])
        std_day0 = std_days[0]
        sprint_day0 = sprint_days[0]
        self.assertIn("habit", [b["kind"] for b in std_day0.occupied])
        self.assertNotIn("habit", [b["kind"] for b in sprint_day0.occupied])
        # 标准档自由区间被运动块切断；冲刺档区间跨越 17:00–18:00
        self.assertFalse(any(s < 1080 and e > 1020 for s, e in std_day0.free))
        self.assertTrue(any(s <= 1020 and e >= 1080 for s, e in sprint_day0.free))

    def test_daily_cap_not_exceeded(self):
        tasks = [task_dict(f"T{i}", 300, importance=5, deadline="2026-12-18 23:55") for i in range(5)]
        plan = plan_week(make_state(tasks=tasks), START)
        for tier in plan["tiers"]:
            cap = tier["params"]["daily_cap_min"]
            self.assertGreater(tier["days"][0]["focus_min"], 0)
            for day in tier["days"]:
                self.assertLessEqual(day["focus_min"], cap, f"{tier['name']}档每日专注超上限")


class CrossMidnightTests(unittest.TestCase):
    def test_note_and_wake_day_attribution(self):
        state = make_state(
            tasks=[task_dict("F", 310, importance=5, deadline="2026-12-15 00:30")],
            events=[{"id": "E", "title": "白天培训", "weekdays": [0], "start": "08:00", "end": "19:00"}],
            bed="00:30",
        )
        plan = plan_week(state, START)
        tier = plan["tiers"][STANDARD]
        day0 = tier["days"][0]
        self.assertEqual(day0["window"]["end_min"], 1470)
        task_blocks = [b for b in day0["blocks"] if b["kind"] == "task"]
        cross = [b for b in task_blocks if b["note"] == "跨日"]
        self.assertEqual(len(cross), 1)
        self.assertEqual(cross[0]["start_min"], 1420)
        self.assertEqual(cross[0]["end_min"], 1470)  # 次日 00:30，统计仍归周一
        self.assertEqual(day0["focus_min"], 290)
        f = row_of(tier, "F")
        self.assertEqual(f["status"], "滑档")
        self.assertEqual(f["gap_min"], 20)


class StatusTests(unittest.TestCase):
    def test_expired_task(self):
        state = make_state(tasks=[task_dict("OLD", 60, importance=5, deadline="2026-12-13 23:55")])
        plan = plan_week(state, START)
        row = row_of(plan["tiers"][STANDARD], "OLD")
        self.assertEqual(row["status"], "滑档")
        self.assertEqual(row["note"], "DDL 已过期")
        self.assertEqual(row["gap_min"], 60)

    def test_empty_tasks(self):
        plan = plan_week(make_state(), START)
        self.assertEqual(len(plan["tiers"]), 3)
        for tier in plan["tiers"]:
            self.assertIsNone(tier["metrics"]["completion_rate"])
            self.assertEqual(len(tier["days"]), 7)
            self.assertEqual(tier["metrics"]["focus_min"], 0)
            self.assertTrue(tier["feasibility"]["ok"])


class SwitchMetricTests(unittest.TestCase):
    def test_adjacent_task_switch_counted(self):
        state = make_state(
            tasks=[
                task_dict("X", 60, importance=5),
                task_dict("Y", 60, importance=5),
            ]
        )
        plan = plan_week(state, START)
        self.assertEqual(plan["tiers"][STANDARD]["metrics"]["switches_before"], 1)


if __name__ == "__main__":
    unittest.main()
