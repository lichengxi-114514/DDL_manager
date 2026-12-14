import itertools
import random
import unittest
from datetime import date, datetime, timedelta

from timeplanner.optimizer import MAX_DP_SLOTS, optimize_placement
from timeplanner.scheduler import WorkSlot, count_switches, deadline_minutes
from timeplanner.models import Task, empty_state, parse_state
from timeplanner.tiers import plan_week

START = date(2026, 12, 14)


def make_task(tid, deadline_dm=5000):
    deadline = datetime.combine(START, datetime.min.time()) + timedelta(minutes=deadline_dm)
    return Task(id=tid, title=tid, deadline=deadline, duration_min=60, importance=3)


def make_window(task_ids, lengths=None, day=0, interval=1, gap=10):
    lengths = lengths or [60] * len(task_ids)
    slots, pos = [], 0
    for length, tid in zip(lengths, task_ids):
        slots.append(
            WorkSlot(day=day, interval=interval, start=pos, end=pos + length,
                     task_id=tid, minutes=length if tid else 0)
        )
        pos += length + gap
    return slots


def tasks_for(*ids, tight=None):
    tight = tight or {}
    return [make_task(tid, deadline_dm=tight.get(tid, 5000)) for tid in ids]


class DpReorderTests(unittest.TestCase):
    def test_alternating_regrouped(self):
        slots = make_window(["A", "B", "A", "B"])
        self.assertEqual(count_switches(slots), 3)
        out = optimize_placement(slots, tasks_for("A", "B"), START)
        self.assertEqual(count_switches(out), 1)
        self.assertEqual(sorted(s.task_id for s in out), ["A", "A", "B", "B"])
        for before, after in zip(slots, out):
            self.assertEqual((before.start, before.end), (after.start, after.end))

    def test_deadline_constraint_respected(self):
        # X 的 deadline 恰为第 2 段结束（130 之后不可行）；无约束最优 Y,Y,X,X 非法
        slots = make_window(["Y", "X", "X", "Y"])
        ends = [s.end for s in slots]
        out = optimize_placement(slots, tasks_for("X", "Y", tight={"X": 200}), START)
        deadlines = {t.id: deadline_minutes(t, START) for t in tasks_for("X", "Y", tight={"X": 200})}
        for slot in out:
            self.assertLessEqual(slot.end, deadlines[slot.task_id], "切片结束不得晚于 deadline")
        self.assertEqual(count_switches(out), 1)
        self.assertTrue(all(e == 60 + 70 * i for i, e in enumerate(ends)))

    def test_only_equal_length_permuted(self):
        slots = make_window(["A", "B", "C"], lengths=[60, 60, 40])
        out = optimize_placement(slots, tasks_for("A", "B", "C"), START)
        self.assertEqual((out[2].task_id, out[2].start, out[2].end, out[2].minutes), ("C", 140, 180, 40))

    def test_fallback_above_dp_limit(self):
        n = MAX_DP_SLOTS + 2
        seq = ["A" if i % 2 == 0 else "B" for i in range(n)]
        slots = make_window(seq)
        self.assertEqual(count_switches(slots), n - 1)
        out = optimize_placement(slots, tasks_for("A", "B"), START)
        self.assertEqual(count_switches(out), 1)  # 同任务聚拢

    def test_partial_and_empty_slots_fixed(self):
        slots = make_window(["A", None, "B", "A"], lengths=[60, 60, 60, 60])
        slots[1].minutes = 0
        slots[3].minutes = 30  # 部分填充段：minutes < 段长，不参与置换
        out = optimize_placement(slots, tasks_for("A", "B"), START)
        self.assertIsNone(out[1].task_id)
        self.assertEqual((out[3].task_id, out[3].minutes), ("A", 30))


class BruteForceTests(unittest.TestCase):
    def test_dp_matches_brute_force_with_deadlines(self):
        rng = random.Random(20261214)
        deadline_opts = (5000, None)  # None 表示"收紧到其最后一段的结束"
        for _ in range(120):
            m = rng.randrange(2, 8)
            ids = ["A", "B", "C"][: rng.randrange(2, 4)]
            seq = [rng.choice(ids) for _ in range(m)]
            lengths = [60] * m
            slots, pos = [], 0
            for length, tid in zip(lengths, seq):
                slots.append(WorkSlot(day=0, interval=1, start=pos, end=pos + length,
                                      task_id=tid, minutes=length))
                pos += length + 10
            ends = [s.end for s in slots]
            task_list = []
            for tid in set(seq):
                choice = rng.choice(deadline_opts)
                dm = choice if choice is not None else max(e for e, t in zip(ends, seq) if t == tid)
                task_list.append(make_task(tid, deadline_dm=dm))
            deadlines = {t.id: deadline_minutes(t, START) for t in task_list}
            slices = [(s.task_id, s.minutes) for s in slots]
            brute = None
            for perm in itertools.permutations(range(m)):
                if all(ends[pos_] <= deadlines[slices[perm[pos_]][0]] for pos_ in range(m)):
                    cost = sum(1 for a, b in zip(perm, perm[1:]) if slices[a][0] != slices[b][0])
                    brute = cost if brute is None else min(brute, cost)
            out = optimize_placement(slots, task_list, START)
            for slot in out:
                self.assertLessEqual(slot.end, deadlines[slot.task_id])
            self.assertEqual(count_switches(out), brute, f"DP 应与暴力最优一致：seq={seq}")


class ConservationTests(unittest.TestCase):
    def test_random_conservation_and_not_worse(self):
        rng = random.Random(7)
        for _ in range(120):
            m = rng.randrange(2, 7)
            length_choices = [40, 60, 60, 90]
            task_ids = []
            lengths = []
            for _ in range(m):
                lengths.append(rng.choice(length_choices))
                task_ids.append(rng.choice(["A", "B", "C", None, None]))
            slots = make_window(task_ids, lengths)
            for slot in slots:  # 随机制造部分填充段
                if slot.task_id is not None and rng.random() < 0.25:
                    slot.minutes = rng.choice([20, 30])
            before = count_switches(slots)
            before_minutes = {}
            for slot in slots:
                if slot.task_id is not None:
                    before_minutes[slot.task_id] = before_minutes.get(slot.task_id, 0) + slot.minutes
            out = optimize_placement(slots, tasks_for("A", "B", "C"), START)
            self.assertLessEqual(count_switches(out), before)
            after_minutes = {}
            for before_slot, after_slot in zip(slots, out):
                self.assertEqual((before_slot.start, before_slot.end), (after_slot.start, after_slot.end))
                if before_slot.task_id is None:
                    self.assertIsNone(after_slot.task_id)
                elif before_slot.minutes < before_slot.end - before_slot.start:
                    self.assertEqual((after_slot.task_id, after_slot.minutes),
                                     (before_slot.task_id, before_slot.minutes))  # 部分段固定
                else:
                    self.assertIsNotNone(after_slot.task_id)
                    self.assertEqual(after_slot.minutes, after_slot.end - after_slot.start)
                if after_slot.task_id is not None:
                    after_minutes[after_slot.task_id] = after_minutes.get(after_slot.task_id, 0) + after_slot.minutes
            self.assertEqual(before_minutes, after_minutes, "窗口内各任务分钟数须守恒")


class PlanIntegrationTests(unittest.TestCase):
    def test_metrics_include_optimized_switch_count(self):
        raw = empty_state()
        raw["tasks"] = [
            {"id": "X", "title": "X", "deadline": "2026-12-16 23:55", "duration_min": 60, "importance": 5},
            {"id": "Y", "title": "Y", "deadline": "2026-12-16 23:55", "duration_min": 60, "importance": 5},
        ]
        plan = plan_week(parse_state(raw), START)
        for tier in plan["tiers"]:
            self.assertIn("switches_after", tier["metrics"])
            self.assertLessEqual(tier["metrics"]["switches_after"], tier["metrics"]["switches_before"])
            for day in tier["days"]:
                task_minutes = sum(b["end_min"] - b["start_min"] for b in day["blocks"] if b["kind"] == "task")
                self.assertEqual(task_minutes, day["focus_min"])


if __name__ == "__main__":
    unittest.main()
