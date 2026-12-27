import unittest
from datetime import date

from timeplanner.models import empty_state, parse_state
from timeplanner.tiers import DEFAULT_TIERS, FLEX_MEAL_SHIFT_MAX, build_week, plan_week, resolve_meals

START = date(2026, 12, 14)  # 周一
STANDARD, SPRINT = 1, 2


def make_state(flexible=True, events=None, optional_habits=None, meals=None, wake="07:30", bed="23:30"):
    raw = empty_state()
    raw["habits"]["wake"] = wake
    raw["habits"]["bed"] = bed
    raw["habits"]["flexible_meals"] = flexible
    if meals:
        raw["habits"]["meals"] = meals
    if optional_habits:
        raw["habits"]["optional_habits"] = optional_habits
    raw["events"] = events or []
    return parse_state(raw)


def event(eid, start, end, weekdays):
    return {"id": eid, "title": eid, "weekdays": weekdays, "start": start, "end": end}


def meal_of(day_plan, name):
    return next(b for b in day_plan.occupied if b["kind"] == "meal" and b["title"] == name)


class FlexOffTests(unittest.TestCase):
    def test_conflict_kept_when_off(self):
        state = make_state(flexible=False, events=[event("课", "11:40", "12:30", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"], lunch["note"]), (720, 780, None))


class FlexibleShiftTests(unittest.TestCase):
    def test_no_conflict_keeps_nominal(self):
        state = make_state(events=[event("课", "08:00", "09:40", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        for meal in [b for b in days[0].occupied if b["kind"] == "meal"]:
            self.assertIsNone(meal["note"])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"]), (720, 780))

    def test_conflict_shifts_to_nearest_later_slot(self):
        state = make_state(events=[event("课", "11:40", "12:30", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"]), (750, 810))  # 12:30–13:30
        self.assertEqual(lunch["note"], "推后 30 分钟")
        # 周二无冲突，保持原时间
        tuesday = meal_of(days[1], "午餐")
        self.assertEqual((tuesday["start"], tuesday["end"], tuesday["note"]), (720, 780, None))
        # 自由区间已扣除平移后的午餐
        self.assertFalse(any(s < 810 and e > 750 for s, e in days[0].free))

    def test_conflict_shifts_earlier_when_later_unreachable(self):
        state = make_state(events=[event("课", "12:40", "14:00", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"]), (700, 760))  # 11:40–12:40
        self.assertEqual(lunch["note"], "提前 20 分钟")

    def test_equal_distance_prefers_later(self):
        state = make_state(events=[event("课", "12:00", "13:00", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"]), (780, 840))  # 13:00–14:00
        self.assertEqual(lunch["note"], "推后 60 分钟")

    def test_shift_capped_at_max_and_warns(self):
        state = make_state(events=[event("全天", "11:00", "14:10", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        self.assertEqual((lunch["start"], lunch["end"]), (720, 780))
        self.assertEqual(lunch["note"], "无法避让")
        plan = plan_week(state, START)
        codes = [w["code"] for w in plan["tiers"][STANDARD]["warnings"]]
        self.assertIn("meal_conflict", codes)
        message = next(w["message"] for w in plan["tiers"][STANDARD]["warnings"] if w["code"] == "meal_conflict")
        self.assertIn(f"±{FLEX_MEAL_SHIFT_MAX} 分钟", message)
        # 其余各天无冲突，不受影响
        self.assertIsNone(meal_of(days[1], "午餐")["note"])

    def test_shift_never_overlaps_other_meals(self):
        meals = [
            {"name": "早餐", "start": "07:30", "end": "08:00"},
            {"name": "午餐", "start": "12:00", "end": "13:00"},
            {"name": "晚餐", "start": "13:30", "end": "14:30"},
        ]
        state = make_state(meals=meals, events=[event("课", "12:00", "13:00", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        lunch = meal_of(days[0], "午餐")
        # +60 会压到晚餐（13:30–14:30），只能提前 60 分钟
        self.assertEqual((lunch["start"], lunch["end"]), (660, 720))
        self.assertEqual(lunch["note"], "提前 60 分钟")

    def test_breakfast_at_wake_cannot_shift_earlier(self):
        state = make_state(events=[event("早课", "07:30", "08:30", [0])])
        days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        breakfast = meal_of(days[0], "早餐")
        self.assertEqual((breakfast["start"], breakfast["end"]), (510, 540))  # 08:30–09:00
        self.assertEqual(breakfast["note"], "推后 60 分钟")

    def test_optional_habit_is_obstacle_only_when_kept(self):
        state = make_state(optional_habits=[{"name": "锻炼", "start": "12:00", "end": "13:00"}])
        std_days, _, _ = build_week(state, START, DEFAULT_TIERS[STANDARD])
        sprint_days, _, _ = build_week(state, START, DEFAULT_TIERS[SPRINT])
        std_lunch = meal_of(std_days[0], "午餐")
        self.assertEqual((std_lunch["start"], std_lunch["end"]), (780, 840))
        self.assertEqual(std_lunch["note"], "推后 60 分钟")
        sprint_lunch = meal_of(sprint_days[0], "午餐")
        self.assertEqual((sprint_lunch["start"], sprint_lunch["end"], sprint_lunch["note"]), (720, 780, None))


class PlanExportTests(unittest.TestCase):
    def test_params_and_note_exported(self):
        state = make_state(events=[event("课", "11:40", "12:30", [0])])
        plan = plan_week(state, START)
        tier = plan["tiers"][STANDARD]
        self.assertTrue(tier["params"]["flexible_meals"])
        day0 = tier["days"][0]
        lunch = next(b for b in day0["blocks"] if b["kind"] == "meal" and b["title"] == "午餐")
        self.assertEqual((lunch["start_min"], lunch["end_min"]), (750, 810))
        self.assertEqual(lunch["note"], "推后 30 分钟")

        off_plan = plan_week(make_state(flexible=False, events=[event("课", "11:40", "12:30", [0])]), START)
        off_tier = off_plan["tiers"][STANDARD]
        self.assertFalse(off_tier["params"]["flexible_meals"])
        off_lunch = next(b for b in off_tier["days"][0]["blocks"] if b["kind"] == "meal" and b["title"] == "午餐")
        self.assertEqual((off_lunch["start_min"], off_lunch["end_min"], off_lunch["note"]), (720, 780, None))

    def test_resolve_meals_direct(self):
        state = make_state(events=[event("课", "11:40", "12:30", [0])])
        result = resolve_meals(state.habits, [e for e in state.events], ())
        self.assertEqual([(m["title"], m["start"], m["end"]) for m in result], [
            ("早餐", 450, 480),
            ("午餐", 750, 810),
            ("晚餐", 1080, 1140),
        ])
        self.assertEqual([m["note"] for m in result], [None, "推后 30 分钟", None])


if __name__ == "__main__":
    unittest.main()
