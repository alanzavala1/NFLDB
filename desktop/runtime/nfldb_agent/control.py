"""Per-run cancellation and resource limits, kept outside conversational state."""
from dataclasses import dataclass, field
import threading
import time


class ResearchError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class Control:
    cancelled: threading.Event = field(default_factory=threading.Event)
    deadline: float = field(default_factory=lambda: time.monotonic() + 90)

    def check(self):
        if self.cancelled.is_set():
            raise ResearchError("cancelled")
        if time.monotonic() >= self.deadline:
            raise ResearchError("time_limit")
