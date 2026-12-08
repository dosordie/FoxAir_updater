"""UART scheduling under a deterministic monotonic clock, without a VM."""
import unittest
from tools.testvm.work_lab.serial_scheduler import WireScheduler


class SerialSchedulerTests(unittest.TestCase):
    def test_long_phase_gap_applies_on_both_sides_of_status(self):
        q = self.scheduler
        q.enqueue(b"ACK", priority=0)
        q.enqueue(b"status", separation=1)
        self.now += .04
        self.assertEqual(q.flush(self.write).payload, b"ACK")
        self.now += .99
        self.assertIsNone(q.flush(self.write))
        self.now += .02
        self.assertEqual(q.flush(self.write).payload, b"status")
        q.enqueue(b"next-ACK", priority=0)
        self.now += .21
        self.assertIsNone(q.flush(self.write))
        self.now += .8
        self.assertEqual(q.flush(self.write).payload, b"next-ACK")

    def test_invalid_timing_cannot_create_an_unbounded_or_busy_deadline(self):
        for values in ({"gap": -1}, {"gap": float("nan")}, {"turnaround": float("inf")}, {"retry": 0}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                WireScheduler(**values)

    def setUp(self):
        self.now = 10.0
        self.scheduler = WireScheduler(clock=lambda: self.now)
        self.output = []

    def write(self, payload):
        self.output.append(payload)
        return len(payload)

    def test_response_turnaround_and_interframe_gap(self):
        q = self.scheduler
        q.enqueue(b"C371")
        q.enqueue(b"C36E")
        self.assertIsNone(q.flush(self.write))
        self.now += .04
        self.assertEqual(q.flush(self.write).payload, b"C371")
        self.now += .199
        self.assertIsNone(q.flush(self.write))
        self.now += .002
        self.assertEqual(q.flush(self.write).payload, b"C36E")

    def test_pending_ack_reserves_slot_before_phase_status(self):
        q = self.scheduler
        q.enqueue(b"status3", priority=2)
        self.now += .04
        q.enqueue(b"last-ACK", priority=0)
        self.assertIsNone(q.flush(self.write))
        self.now += .04
        self.assertEqual(q.flush(self.write).payload, b"last-ACK")
        self.now += .2
        self.assertEqual(q.flush(self.write).payload, b"status3")

    def test_partial_frame_cannot_be_interleaved_by_a_later_ack(self):
        q = self.scheduler
        q.enqueue(b"status3")
        self.now += .04
        self.assertIsNone(q.flush(lambda data: self.write(data[:2])))
        q.enqueue(b"ACK", priority=0)
        self.now += .011
        self.assertEqual(q.flush(self.write).payload, b"status3")
        self.assertEqual(b"".join(self.output), b"status3")
        self.now += .2
        self.assertEqual(q.flush(self.write).payload, b"ACK")

    def test_backpressure_retains_bytes_and_does_not_busy_spin(self):
        q = self.scheduler
        q.enqueue(b"ACK")
        self.now += .04
        def blocked(_):
            raise BlockingIOError()
        self.assertIsNone(q.flush(blocked))
        self.assertGreater(q.timeout(), 0)
        self.assertIsNone(q.flush(self.write))
        self.now += .011
        self.assertEqual(q.flush(self.write).payload, b"ACK")
        self.assertEqual(self.output, [b"ACK"])

    def test_repeated_status_does_not_delay_or_duplicate_it(self):
        q = self.scheduler
        q.enqueue(b"status3", key="status", at=20)
        self.now = 19
        q.enqueue(b"status3", key="status", at=22)
        self.now = 20
        self.assertEqual(q.flush(self.write).payload, b"status3")
        self.assertIsNone(q.deadline())

    def test_cancelled_status_retry_never_leaks_into_next_phase(self):
        q = self.scheduler
        q.enqueue(b"status3", key="status3")
        q.cancel("status3")
        self.now += 1
        self.assertIsNone(q.flush(self.write))
        self.assertEqual(self.output, [])
        self.assertEqual(q.timeout(), .25)

    def test_future_timer_does_not_force_a_long_blocking_select(self):
        self.scheduler.enqueue(b"status5", at=300)
        self.assertEqual(self.scheduler.timeout(), .25)
        self.assertEqual(self.output, [])

    def test_coalescing_never_changes_a_status3_retry_into_premature_status5(self):
        q = self.scheduler
        q.enqueue(b"status3", key="phase", at=20)
        with self.assertRaises(ValueError):
            q.enqueue(b"status5", key="phase", at=300)

    def test_ack_can_overtake_a_status_if_backpressure_sent_no_bytes(self):
        q = self.scheduler
        q.enqueue(b"status", priority=2)
        self.now += .04
        self.assertIsNone(q.flush(lambda data: 0))
        q.enqueue(b"ACK", priority=0)
        self.now += .04
        self.assertEqual(q.flush(self.write).payload, b"ACK")
