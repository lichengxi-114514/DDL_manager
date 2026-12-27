import unittest

from timeplanner.models import (
    MAX_EVENTS,
    MAX_TASKS,
    ValidationError,
    empty_state,
    format_hhmm,
    parse_state,
)


def make_event(**overrides):
    event = {
        "id": "e1",
        "title": "高数课",
        "weekdays": [0, 2],
        "start": "09:00",
        "end": "10:30",
    }
    event.update(overrides)
    return event


def make_task(**overrides):
    task = {
        "id": "t1",
        "title": "实验报告",
        "deadline": "2026-12-20 23:55",
        "duration_min": 120,
        "importance": 4,
        "splittable": True,
        "min_chunk_min": 30,
    }
    task.update(overrides)
    return task


def state_with(**overrides):
    state = empty_state()
    state.update(overrides)
    return state


class ParseStateTest(unittest.TestCase):
    def assert_field_error(self, raw, prefix):
        with self.assertRaises(ValidationError) as ctx:
            parse_state(raw)
        fields = [f["field"] for f in ctx.exception.fields]
        self.assertTrue(
            any(field == prefix or field.startswith(prefix) for field in fields),
            f"期望字段 {prefix} 报错，实际: {fields}",
        )

    def test_empty_skeleton_is_valid(self):
        state = parse_state(empty_state())
        self.assertEqual(state.habits.wake, 450)
        self.assertEqual(state.habits.bed, 1410)
        self.assertEqual(len(state.habits.meals), 3)
        self.assertEqual(state.events, ())
        self.assertEqual(state.tasks, ())

    def test_full_state_parses_values(self):
        state = parse_state(state_with(
            events=[make_event()],
            tasks=[make_task()],
        ))
        event = state.events[0]
        self.assertEqual(event.weekdays, (0, 2))
        self.assertEqual((event.start, event.end), (540, 630))
        task = state.tasks[0]
        self.assertEqual(task.duration_min, 120)
        self.assertEqual(task.importance, 4)
        self.assertEqual(task.min_chunk_min, 30)

    def test_cross_midnight_bed_adds_one_day(self):
        raw = empty_state()
        raw["habits"]["wake"] = "07:30"
        raw["habits"]["bed"] = "00:30"
        state = parse_state(raw)
        self.assertEqual(state.habits.wake, 450)
        self.assertEqual(state.habits.bed, 1470)
        self.assertEqual(state.habits.bed_same_day, 1440)

    def test_bed_equal_wake_rejected(self):
        raw = empty_state()
        raw["habits"]["bed"] = "07:30"
        self.assert_field_error(raw, "habits.bed")

    def test_event_end_not_after_start_rejected(self):
        self.assert_field_error(state_with(events=[make_event(start="10:00", end="10:00")]), "events[0].end")

    def test_importance_out_of_range_rejected(self):
        self.assert_field_error(state_with(tasks=[make_task(importance=6)]), "tasks[0].importance")
        self.assert_field_error(state_with(tasks=[make_task(importance=0)]), "tasks[0].importance")

    def test_bad_deadline_format_rejected(self):
        self.assert_field_error(state_with(tasks=[make_task(deadline="2026/12/20 23:55")]), "tasks[0].deadline")
        self.assert_field_error(state_with(tasks=[make_task(deadline="2026-12-20")]), "tasks[0].deadline")

    def test_missing_title_rejected(self):
        self.assert_field_error(state_with(events=[make_event(title="")]), "events[0].title")
        self.assert_field_error(state_with(tasks=[make_task(title="  ")]), "tasks[0].title")

    def test_non_aligned_wake_rejected(self):
        raw = empty_state()
        raw["habits"]["wake"] = "07:33"
        self.assert_field_error(raw, "habits.wake")

    def test_non_aligned_event_time_rejected(self):
        self.assert_field_error(state_with(events=[make_event(start="09:03")]), "events[0].start")

    def test_non_aligned_deadline_rejected(self):
        self.assert_field_error(state_with(tasks=[make_task(deadline="2026-12-20 23:57")]), "tasks[0].deadline")

    def test_event_intersecting_sleep_rejected(self):
        # 起床 07:30：早于起床 → 相交
        self.assert_field_error(state_with(events=[make_event(start="06:30", end="07:30")]), "events[0]")
        # 就寝 23:30：晚于就寝 → 相交
        self.assert_field_error(state_with(events=[make_event(start="22:30", end="23:40")]), "events[0]")

    def test_event_adjacent_to_bedtime_passes(self):
        state = parse_state(state_with(events=[make_event(start="22:30", end="23:30")]))
        self.assertEqual(len(state.events), 1)

    def test_late_night_event_passes_when_window_crosses_midnight(self):
        raw = empty_state()
        raw["habits"]["bed"] = "00:30"
        raw["events"] = [make_event(start="23:00", end="23:55")]
        state = parse_state(raw)
        self.assertEqual(len(state.events), 1)

    def test_meal_count_must_be_three(self):
        raw = empty_state()
        raw["habits"]["meals"] = raw["habits"]["meals"][:2]
        self.assert_field_error(raw, "habits.meals")

    def test_flexible_meals_default_false(self):
        self.assertFalse(parse_state(empty_state()).habits.flexible_meals)
        raw = empty_state()
        raw["habits"].pop("flexible_meals")  # 旧版保存的状态没有该字段
        self.assertFalse(parse_state(raw).habits.flexible_meals)

    def test_flexible_meals_parsed_true(self):
        raw = empty_state()
        raw["habits"]["flexible_meals"] = True
        self.assertTrue(parse_state(raw).habits.flexible_meals)

    def test_flexible_meals_must_be_bool(self):
        raw = empty_state()
        raw["habits"]["flexible_meals"] = "yes"
        self.assert_field_error(raw, "habits.flexible_meals")

    def test_event_count_limit(self):
        events = [make_event(id=f"e{i}") for i in range(MAX_EVENTS + 1)]
        self.assert_field_error(state_with(events=events), "events")

    def test_task_count_limit(self):
        tasks = [make_task(id=f"t{i}") for i in range(MAX_TASKS + 1)]
        self.assert_field_error(state_with(tasks=tasks), "tasks")

    def test_duplicate_ids_rejected(self):
        self.assert_field_error(
            state_with(events=[make_event(), make_event()]), "events[1].id"
        )
        self.assert_field_error(
            state_with(tasks=[make_task(), make_task()]), "tasks[1].id"
        )


class FormatTest(unittest.TestCase):
    def test_format_same_day(self):
        self.assertEqual(format_hhmm(450), "07:30")

    def test_format_boundary(self):
        self.assertEqual(format_hhmm(1440), "次日 00:00")

    def test_format_next_day(self):
        self.assertEqual(format_hhmm(1470), "次日 00:30")


if __name__ == "__main__":
    unittest.main()
