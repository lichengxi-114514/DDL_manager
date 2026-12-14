import random
import unittest

from timeplanner.intervals import merge_intervals, segment_free_interval, subtract_intervals
from timeplanner.models import format_hhmm


class MergeIntervalsTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(merge_intervals([]), [])

    def test_overlapping(self):
        self.assertEqual(merge_intervals([(0, 10), (5, 15)]), [(0, 15)])

    def test_adjacent_merge(self):
        self.assertEqual(merge_intervals([(0, 10), (10, 20)]), [(0, 20)])

    def test_contained(self):
        self.assertEqual(merge_intervals([(0, 30), (5, 10)]), [(0, 30)])

    def test_disjoint_sorted(self):
        self.assertEqual(merge_intervals([(40, 50), (0, 10)]), [(0, 10), (40, 50)])

    def test_zero_length_ignored(self):
        self.assertEqual(merge_intervals([(5, 5), (0, 10)]), [(0, 10)])


class SubtractIntervalsTest(unittest.TestCase):
    def test_middle_block(self):
        self.assertEqual(subtract_intervals((0, 100), [(20, 30)]), [(0, 20), (30, 100)])

    def test_full_cover(self):
        self.assertEqual(subtract_intervals((0, 100), [(0, 50), (50, 100)]), [])

    def test_block_outside(self):
        self.assertEqual(subtract_intervals((0, 100), [(200, 300)]), [(0, 100)])

    def test_partial_start(self):
        self.assertEqual(subtract_intervals((0, 100), [(0, 20)]), [(20, 100)])

    def test_partial_end(self):
        self.assertEqual(subtract_intervals((0, 100), [(90, 120)]), [(0, 90)])

    def test_overlapping_blocks(self):
        self.assertEqual(
            subtract_intervals((0, 100), [(10, 40), (30, 60)]),
            [(0, 10), (60, 100)],
        )


class SegmentFreeIntervalTest(unittest.TestCase):
    def test_evenly_sliced(self):
        slots, leftover = segment_free_interval(0, 180, 60, 10, 30)
        self.assertEqual(slots, [(0, 60), (70, 130), (140, 180)])
        self.assertEqual(leftover, 0)

    def test_tail_merged_into_previous(self):
        # 模板 60/10、区间 165 → 末段 25 < 30，并入前一段：60 + 95
        slots, leftover = segment_free_interval(0, 165, 60, 10, 30)
        self.assertEqual(slots, [(0, 60), (70, 165)])
        self.assertEqual([e - s for s, e in slots], [60, 95])
        self.assertEqual(leftover, 0)

    def test_exact_session(self):
        self.assertEqual(segment_free_interval(0, 90, 90, 20, 30)[0], [(0, 90)])

    def test_interval_too_short(self):
        slots, leftover = segment_free_interval(0, 25, 60, 10, 30)
        self.assertEqual(slots, [])
        self.assertEqual(leftover, 25)

    def test_tail_equal_min_chunk_kept(self):
        slots, leftover = segment_free_interval(0, 100, 60, 10, 30)
        self.assertEqual(slots, [(0, 60), (70, 100)])
        self.assertEqual(leftover, 0)

    def test_window_cross_midnight_math(self):
        # 窗口 07:30 – 次日 00:30 内的晚间自由段 21:00 – 次日 00:30
        start, end = 21 * 60, 1470
        free = subtract_intervals((450, 1470), [(720, 780)])
        self.assertEqual(free, [(450, 720), (780, 1470)])
        slots, leftover = segment_free_interval(780, 1470, 90, 20, 30)
        self.assertEqual(leftover, 0)
        last_end = slots[-1][1]
        self.assertGreater(last_end, 1440)
        # 分钟数 >1440 的段按"次日"标注
        self.assertTrue(format_hhmm(last_end).startswith("次日"))

    def test_random_slots_within_window(self):
        rng = random.Random(20261214)
        for _ in range(200):
            start = rng.randrange(0, 1200)
            length = rng.randrange(5, 600)
            end = start + length
            session = rng.choice([50, 60, 90])
            brk = rng.choice([5, 10, 20])
            min_chunk = rng.choice([15, 30, 45])
            slots, leftover = segment_free_interval(start, end, session, brk, min_chunk)
            prev_end = None
            for s, e in slots:
                # 所有段 ⊆ 当日窗口
                self.assertGreaterEqual(s, start)
                self.assertLessEqual(e, end)
                self.assertLess(s, e)
                # 段长 ≥ min_chunk（并入产生的延长段只会更长）
                self.assertGreaterEqual(e - s, min_chunk)
                if prev_end is not None:
                    self.assertGreaterEqual(s, prev_end)
                prev_end = e
            self.assertGreaterEqual(leftover, 0)
            work = sum(e - s for s, e in slots)
            self.assertLessEqual(work, length)


if __name__ == "__main__":
    unittest.main()
