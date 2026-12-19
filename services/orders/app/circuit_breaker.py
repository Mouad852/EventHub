"""A process-local circuit breaker for a single remote dependency."""
import threading
import time


class CircuitOpen(Exception):
    pass


class CircuitBreaker:
    def __init__(self, failure_threshold=3, recovery_seconds=15, clock=time.monotonic):
        if failure_threshold < 1 or recovery_seconds <= 0:
            raise ValueError("Circuit breaker limits must be positive")
        self.failure_threshold = failure_threshold
        self.recovery_seconds = recovery_seconds
        self.clock = clock
        self.lock = threading.Lock()
        self.state = "CLOSED"
        self.failures = 0
        self.open_until = 0.0
        self.generation = 0

    def before_call(self):
        with self.lock:
            if self.state == "OPEN":
                if self.clock() < self.open_until:
                    raise CircuitOpen()
                self.state = "HALF_OPEN"
                return self.generation, True
            if self.state == "HALF_OPEN":
                raise CircuitOpen()
            return self.generation, False

    def succeeded(self, permit):
        generation, probe = permit
        with self.lock:
            if generation != self.generation:
                return
            if self.state == "CLOSED" or (probe and self.state == "HALF_OPEN"):
                self.state = "CLOSED"
                self.failures = 0

    def failed(self, permit):
        generation, probe = permit
        with self.lock:
            if generation != self.generation:
                return
            if probe and self.state == "HALF_OPEN":
                self._open()
            elif self.state == "CLOSED":
                self.failures += 1
                if self.failures >= self.failure_threshold:
                    self._open()

    def _open(self):
        self.state = "OPEN"
        self.open_until = self.clock() + self.recovery_seconds
        self.generation += 1
