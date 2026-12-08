"""Nonblocking, frame-atomic transmit scheduling for the lab UART peer.

This module controls only the simulator's outgoing bytes. It neither observes
nor changes PHNIX RAM, OTA counters, board steps or production recovery gates.
All deadlines use a monotonic clock. The caller must keep reading its UART
while waiting for these deadlines and pass a nonblocking writer to flush().
"""
from dataclasses import dataclass
import math
import time


@dataclass
class PendingFrame:
    payload: bytes
    ready_at: float
    priority: int
    sequence: int
    key: str | None = None
    offset: int = 0
    separation: float = 0


class WireScheduler:
    def __init__(self, *, gap=0.2, turnaround=0.04, retry=0.01, clock=time.monotonic):
        if not all(math.isfinite(value) for value in (gap, turnaround, retry)) or gap < 0 or turnaround < 0 or retry <= 0:
            raise ValueError("invalid UART timing")
        self.gap, self.turnaround, self.retry = gap, turnaround, retry
        self.clock = clock
        self.pending = []
        self.active = None
        self.sequence = 0
        self.last_sent_at = None
        self.last_separation = 0
        self.retry_at = 0

    def enqueue(self, payload, *, priority=1, key=None, at=None, separation=None):
        if not payload:
            raise ValueError("empty UART frame")
        if at is not None and not math.isfinite(at):
            raise ValueError("non-finite UART deadline")
        separation = self.gap if separation is None else separation
        if not math.isfinite(separation) or separation < self.gap:
            raise ValueError("invalid UART frame separation")
        ready = max(self.clock() + self.turnaround, at or 0)
        if key is not None:
            for frame in self.pending:
                if frame.key == key:
                    if frame.payload != bytes(payload) or frame.priority != priority or frame.separation != separation:
                        raise ValueError("a coalescing key cannot change its UART frame")
                    # A repeated request must not keep pushing a status out.
                    frame.ready_at = min(frame.ready_at, ready)
                    return
        if len(self.pending) >= 256:
            raise RuntimeError("lab UART transmit queue overflow")
        self.sequence += 1
        self.pending.append(PendingFrame(bytes(payload), ready, priority, self.sequence, key, separation=separation))

    def cancel(self, key):
        """Cancel queued retries; bytes already started on the wire stay atomic."""
        self.pending[:] = [frame for frame in self.pending if frame.key != key]

    def _candidate(self):
        if self.active is not None:
            return self.active
        if self.pending:
            # Reserve the next slot for a pending C371 even if a lower
            # priority phase-status timer has just become due.
            return min(self.pending, key=lambda frame: (frame.priority, frame.ready_at, frame.sequence))
        return None

    def deadline(self):
        frame = self._candidate()
        if frame is None:
            return None
        if self.active is not None and frame.offset:
            return self.retry_at
        gap_end = self.last_sent_at + max(self.last_separation, frame.separation) if self.last_sent_at is not None else 0
        return max(frame.ready_at, gap_end, self.retry_at)

    def timeout(self, maximum=0.25):
        deadline = self.deadline()
        return maximum if deadline is None else min(maximum, max(0, deadline - self.clock()))

    def flush(self, writer):
        """Attempt one nonblocking write; return a frame only after every byte.

        Partial writes keep ownership of the wire until the frame is complete.
        EAGAIN/zero writes retain the bytes and set a finite retry deadline,
        so the event loop can continue receiving instead of spinning.
        """
        frame = self._candidate()
        if frame is None or self.clock() < self.deadline():
            return None
        if self.active is None:
            self.pending.remove(frame)
            self.active = frame
        try:
            written = writer(frame.payload[frame.offset:])
        except (BlockingIOError, InterruptedError):
            written = 0
        remaining = len(frame.payload) - frame.offset
        if written is None or not 0 <= written <= remaining:
            raise RuntimeError("invalid nonblocking UART write result")
        frame.offset += written
        if frame.offset < len(frame.payload):
            self.retry_at = self.clock() + self.retry
            if frame.offset == 0:
                # No byte has gone out: retain priority arbitration so a new
                # ACK can still overtake a status blocked by backpressure.
                self.active = None
                self.pending.append(frame)
            return None
        self.last_sent_at = self.clock()
        self.last_separation = frame.separation
        self.retry_at = 0
        self.active = None
        return frame
