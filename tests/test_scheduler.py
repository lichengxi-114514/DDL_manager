import random
import unittest
from datetime import date, datetime, timedelta

from timeplanner.intervals import segment_free_interval
from timeplanner.models import Task
from timeplanner.scheduler import (
    FreeSpan,
    WorkSlot,
    allocate,
    count_switches,
    deadline_minutes,
    edf_earliest_completion,
    feasibility_check,
)

START = date(2026, 12, 14)  # 周一


def make_task(tid, duration, importance=3, deadline="2026-12-16 23:55", splittable=True, min_chunk=30):
    return Task(
        id=tid,
        title=tid,
        deadline=datetime.strptime(deadline, "%Y-%m-%d %H:%M"),
        duration_min=duration,
        importance=importance,
        splittable=splittable,
        min_chunk_min=min_chunk,
    )


def build_day(day, spans, session, brk, min_chunk=30, interval_base=0):
    """按段模板把一个自由区间列表切为工作段，同时返回对应的 FreeSpan。"""
    slots, free = [], []
    for i, (s, e) in enumerate(spans):
        segs, _ = segment_free_interval(s, e, session, brk, min_chunk)
        for ss, ee in segs:
            slots.append(WorkSlot(day=day, interval=interval_base + i, start=ss, end=ee))
        free.append(FreeSpan(day=day, interval=interval_base + i, start=s, end=e))
    slots.sort(key=lambda x: (x.day, x.start))
    return slots, free


def pairs(chunks):
    return [(c.start, c.end) for c in sorted(chunks, key=lambda c: (c.day, c.start))]


class HandExampleTest(unittest.TestCase):
    """§4.2 手算例：cap=360、A=320/B=200，逐段对照。"""

    def setUp(self):
        self.slots, self.free = build_day(0, [(540, 720), (840, 1020), (1140, 1320)], 60, 10)
        self.a = make_task("A", 320, importance=5, deadline="2026-12-15 23:55")
        self.b = make_task("B", 200, importance=5, deadline="2026-12-16 23:55")

    def test_slot_template(self):
        self.assertEqual(
            pairs(self.slots),
            [(540, 600), (610, 670), (680, 720), (840, 900), (910, 970), (980, 1020),
             (1140, 1200), (1210, 1270), (1280, 1320)],
        )

    def test_hand_example_allocation(self):
        alloc = allocate(self.slots, self.free, [self.a, self.b], 360, START)
        self.assertEqual(
            pairs(c for c in alloc.chunks if c.task_id == "A"),
            [(540, 600), (610, 670), (680, 720), (840, 900), (910, 970), (980, 1020)],
        )
        self.assertEqual(pairs(c for c in alloc.chunks if c.task_id == "B"), [(1140, 1180)])
        self.assertEqual(alloc.per_task_minutes["A"], 320)
        self.assertEqual(alloc.per_task_minutes["B"], 40)
        self.assertEqual(alloc.unfinished["A"], 0)
        self.assertEqual(alloc.unfinished["B"], 160)  # 200 − 40
        self.assertEqual(alloc.day_used, {0: 360})


class PriorityTests(unittest.TestCase):
    def setUp(self):
        self.slots, self.free = build_day(0, [(0, 60), (70, 130)], 60, 10)

    def test_importance_layering_protects_high(self):
        hi = make_task("HI", 120, importance=5)
        lo = make_task("LO", 120, importance=1)
        alloc = allocate(self.slots, self.free, [lo, hi], 10000, START)  # 传入顺序无关
        self.assertEqual(alloc.per_task_minutes["HI"], 120)
        self.assertEqual(alloc.per_task_minutes["LO"], 0)

    def test_importance_beats_earlier_low_deadline(self):
        hi = make_task("HI", 120, importance=5, deadline="2026-12-16 23:55")
        lo = make_task("LO", 120, importance=1, deadline="2026-12-14 23:55")
        alloc = allocate(self.slots, self.free, [hi, lo], 10000, START)
        self.assertEqual(alloc.per_task_minutes["HI"], 120)  # 超载时高重要性优先保住
        self.assertEqual(alloc.per_task_minutes["LO"], 0)
        self.assertEqual(alloc.unfinished["LO"], 120)


class DeadlineTests(unittest.TestCase):
    def test_deadline_clip(self):
        slots, free = build_day(0, [(0, 60)], 60, 10)
        task = make_task("T", 90, deadline="2026-12-14 00:45")
        alloc = allocate(slots, free, [task], 10000, START)
        self.assertEqual(pairs(alloc.chunks), [(0, 45)])
        self.assertEqual(alloc.unfinished["T"], 45)

    def test_deadline_clip_below_min_chunk_skipped(self):
        slots, free = build_day(0, [(0, 60), (70, 130)], 60, 10)
        task = make_task("T", 90, deadline="2026-12-14 00:20")
        alloc = allocate(slots, free, [task], 10000, START)
        self.assertEqual(alloc.chunks, [])
        self.assertEqual(alloc.unfinished["T"], 90)


class DailyCapTests(unittest.TestCase):
    def test_cap_partial_fill_and_stop_day(self):
        slots, free = build_day(0, [(0, 60), (70, 130)], 60, 10)
        t1 = make_task("T1", 100, importance=5)
        t2 = make_task("T2", 30, importance=1)
        alloc = allocate(slots, free, [t1, t2], 40, START)
        self.assertEqual(pairs(alloc.chunks), [(0, 40)])  # 上限剩余 40 ≥ 30，允许放入
        self.assertEqual(alloc.unfinished["T1"], 60)
        self.assertEqual(alloc.per_task_minutes["T2"], 0)  # 当天已停，顺延也无同日后继段
        self.assertEqual(alloc.day_used, {0: 40})

    def test_cap_remainder_below_min_chunk_stops_day(self):
        slots, free = build_day(0, [(0, 60), (70, 130)], 60, 10)
        t1 = make_task("T1", 100)
        alloc = allocate(slots, free, [t1], 20, START)
        self.assertEqual(alloc.chunks, [])  # 上限剩余 20 < 30，整段放弃并停止该天
        self.assertEqual(alloc.unfinished["T1"], 100)


class UnsplittableTests(unittest.TestCase):
    def test_unsplittable_fits_and_blocks_slots(self):
        slots, free = build_day(0, [(0, 60), (100, 200)], 60, 10)
        big = make_task("BIG", 90, importance=5, splittable=False)
        follow = make_task("F", 120, importance=1)
        alloc = allocate(slots, free, [big, follow], 10000, START)
        self.assertEqual(pairs(c for c in alloc.chunks if c.task_id == "BIG"), [(100, 190)])
        self.assertEqual(alloc.unfinished["BIG"], 0)
        # (100,190) 覆盖了 (100,160) 与 (170,200) 两段，后续任务只剩 (0,60)
        self.assertEqual(pairs(c for c in alloc.chunks if c.task_id == "F"), [(0, 60)])
        self.assertEqual(alloc.unfinished["F"], 60)

    def test_unsplittable_too_large(self):
        slots, free = build_day(0, [(0, 60), (100, 190)], 60, 10)
        big = make_task("BIG", 120, splittable=False)
        alloc = allocate(slots, free, [big], 10000, START)
        self.assertEqual(alloc.chunks, [])
        self.assertEqual(alloc.unfinished["BIG"], 120)

    def test_unsplittable_avoids_existing_chunk(self):
        slots, free = build_day(0, [(0, 200)], 60, 10)
        first = make_task("X", 60, importance=5)
        big = make_task("Y", 90, importance=1, splittable=False)
        alloc = allocate(slots, free, [first, big], 10000, START)
        self.assertEqual(pairs(c for c in alloc.chunks if c.task_id == "X"), [(0, 60)])
        self.assertEqual(pairs(c for c in alloc.chunks if c.task_id == "Y"), [(60, 150)])


class RegressionTests(unittest.TestCase):
    def test_expired_deadline_gets_nothing(self):
        slots, free = build_day(0, [(0, 60)], 60, 10)
        task = make_task("OLD", 60, deadline="2026-12-13 23:55")
        alloc = allocate(slots, free, [task], 10000, START)
        self.assertEqual(alloc.chunks, [])
        self.assertEqual(alloc.unfinished["OLD"], 60)

    def test_no_fake_sliding_from_segment_tail(self):
        # 区间 165、任务 140、模板 60/10：末段并入后 60+95，足够排满 140
        slots, free = build_day(0, [(0, 165)], 60, 10)
        task = make_task("T", 140)
        alloc = allocate(slots, free, [task], 10000, START)
        self.assertEqual(alloc.per_task_minutes["T"], 140)
        self.assertEqual(alloc.unfinished["T"], 0)

    def test_feasibility_check(self):
        slots, free = build_day(0, [(0, 60), (70, 130)], 60, 10)
        ok = feasibility_check(slots, free, [make_task("T", 120)], 10000, START)
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["unfinished"], {})
        overloaded = feasibility_check(
            slots, free, [make_task("A", 120), make_task("B", 120)], 10000, START
        )
        self.assertFalse(overloaded["ok"])
        self.assertIn("B", overloaded["unfinished"])

    def test_edf_earliest_completion(self):
        slots, free = build_day(0, [(0, 60), (70, 130)], 60, 10)
        task = make_task("T", 120)
        in_tier = allocate(slots, free, [task], 60, START)  # 档位上限导致滑档
        self.assertEqual(in_tier.unfinished["T"], 60)
        estimates = edf_earliest_completion(slots, free, [task], START)
        self.assertEqual(estimates["T"], 130)  # cap=∞ 时两段排完
        huge = make_task("H", 300)
        self.assertIsNone(edf_earliest_completion(slots, free, [huge], START)["H"])

    def test_count_switches(self):
        s1 = WorkSlot(day=0, interval=1, start=0, end=60, task_id="A", minutes=60)
        s2 = WorkSlot(day=0, interval=1, start=70, end=130, task_id="B", minutes=60)
        s3 = WorkSlot(day=0, interval=1, start=140, end=200, task_id="A", minutes=60)
        s4 = WorkSlot(day=0, interval=2, start=300, end=360, task_id="A", minutes=60)
        self.assertEqual(count_switches([s1, s2, s3, s4]), 2)  # A|B、B|A；跨区间不计数


class RandomInvariantTests(unittest.TestCase):
    def test_random_chunks_stay_valid(self):
        rng = random.Random(20261214)
        for _ in range(200):
            slots, free = [], []
            interval_no = 0
            for d in range(2):
                cursor = d * 1440 + rng.randrange(0, 60) * 5
                session = rng.choice([30, 45, 60, 90])
                brk = rng.choice([5, 10, 20])
                for _ in range(rng.randrange(0, 3)):
                    length = rng.randrange(5, 40) * 5
                    segs, _ = segment_free_interval(cursor, cursor + length, session, brk, 30)
                    for ss, ee in segs:
                        slots.append(WorkSlot(day=d, interval=interval_no, start=ss, end=ee))
                    free.append(FreeSpan(day=d, interval=interval_no, start=cursor, end=cursor + length))
                    interval_no += 1
                    cursor += length + rng.randrange(1, 40) * 5
            slots.sort(key=lambda s: (s.day, s.start))
            tasks = [
                make_task(
                    f"T{i}",
                    rng.randrange(4, 40) * 5,
                    importance=rng.randrange(1, 6),
                    deadline=(datetime.combine(START, datetime.min.time()) + timedelta(minutes=rng.randrange(-200, 4000, 5))).strftime("%Y-%m-%d %H:%M"),
                    splittable=rng.random() < 0.7,
                    min_chunk=rng.choice([5, 10, 30]),
                )
                for i in range(rng.randrange(1, 5))
            ]
            cap = rng.choice([120, 240, 360])
            alloc = allocate(slots, free, tasks, cap, START)
            chunks = sorted(alloc.chunks, key=lambda c: (c.day, c.start))
            for a, b in zip(chunks, chunks[1:]):
                self.assertLessEqual(a.end, b.start, "切片不得重叠")
            by_id = {t.id: t for t in tasks}
            chunk_sums = {t.id: 0 for t in tasks}
            for c in chunks:
                self.assertLessEqual(c.end, deadline_minutes(by_id[c.task_id], START), "切片须在 deadline 前结束")
                self.assertTrue(
                    any(f.day == c.day and f.start <= c.start and c.end <= f.end for f in free),
                    f"切片 {c} 必须落在当日某个自由区间内",
                )
                chunk_sums[c.task_id] += c.end - c.start
            for t in tasks:
                self.assertLessEqual(alloc.per_task_minutes[t.id], t.duration_min)
                self.assertEqual(alloc.per_task_minutes[t.id], chunk_sums[t.id])
                self.assertEqual(alloc.unfinished[t.id], t.duration_min - alloc.per_task_minutes[t.id])
            for used in alloc.day_used.values():
                self.assertLessEqual(used, cap, "每日任务分钟不得超过上限")


if __name__ == "__main__":
    unittest.main()
