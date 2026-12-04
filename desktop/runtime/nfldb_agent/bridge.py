"""Private, versioned parent/child JSON-line protocol. Stdout is protocol only."""
import json
import queue
import sys
import threading
import uuid
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, StringConstraints

from nfldb_agent.control import Control, ResearchError
from nfldb_agent.harness import Harness
from nfldb_agent.model import ResponsesModel


Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Run(Command):
    type: Literal["run"]
    runId: Identifier
    sessionId: Identifier
    newSession: bool
    model: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    question: Annotated[str, StringConstraints(min_length=1, max_length=4000)]


class Cancel(Command):
    type: Literal["cancel"]
    runId: Identifier


class Token(Command):
    type: Literal["token"]
    runId: Identifier
    requestId: Identifier
    accessToken: Annotated[str, StringConstraints(min_length=1, max_length=32_768)]


class Shutdown(Command):
    type: Literal["shutdown"]


COMMANDS = TypeAdapter(Annotated[Union[Run, Cancel, Token, Shutdown], Field(discriminator="type")])


class Bridge:
    def __init__(self, output=sys.stdout, harness=None, adapter_factory=ResponsesModel):
        self.output, self.harness = output, harness or Harness()
        self.adapter_factory = adapter_factory
        self.lock = threading.RLock()
        self.active = None
        self.pending_tokens = {}

    def emit(self, message):
        with self.lock:
            self.output.write(json.dumps(message, ensure_ascii=True, allow_nan=False) + "\n")
            self.output.flush()

    def token(self, run: Run, control: Control):
        request_id = str(uuid.uuid4())
        mailbox = queue.Queue(maxsize=1)
        with self.lock:
            self.pending_tokens[request_id] = (run.runId, mailbox)
        try:
            self.emit({"type": "token_request", "runId": run.runId, "requestId": request_id})
            for _ in range(200):
                control.check()
                try: return mailbox.get(timeout=0.1)
                except queue.Empty: pass
            raise ResearchError("token_unavailable")
        finally:
            with self.lock: self.pending_tokens.pop(request_id, None)

    def run(self, request: Run, control: Control):
        try:
            adapter = self.adapter_factory(lambda: self.token(request, control), control)
            result = self.harness.ask(session_id=request.sessionId, new_session=request.newSession,
                model=request.model, question=request.question, adapter=adapter, control=control,
                progress=lambda stage: self.emit({"type": "progress", "runId": request.runId, "stage": stage}))
            with self.lock:
                if control.cancelled.is_set(): raise ResearchError("cancelled")
                self.finish(request.runId, {"type": "result", "runId": request.runId, **result})
        except ResearchError as error:
            self.finish(request.runId, {"type": "failed", "runId": request.runId, "code": error.code})
        except Exception:
            # Provider errors and tracebacks can contain tokens or protocol payloads.
            self.finish(request.runId, {"type": "failed", "runId": request.runId, "code": "runtime_error"})

    def finish(self, run_id, message):
        with self.lock:
            if self.active and self.active[0] == run_id: self.active = None
            self.emit(message)

    def accept(self, command):
        with self.lock:
            if isinstance(command, Token):
                pending = self.pending_tokens.get(command.requestId)
                if pending and pending[0] == command.runId:
                    try: pending[1].put_nowait(command.accessToken)
                    except queue.Full: pass
            elif isinstance(command, Run):
                if self.active:
                    self.emit({"type": "failed", "runId": command.runId, "code": "run_busy"})
                else:
                    control = Control()
                    self.active = (command.runId, control)
                    threading.Thread(target=self.run, args=(command, control), daemon=True).start()
            elif isinstance(command, Cancel):
                if self.active and self.active[0] == command.runId: self.active[1].cancelled.set()
            elif isinstance(command, Shutdown):
                if self.active: self.active[1].cancelled.set()
                return False
        return True


def serve():
    bridge = Bridge()
    bridge.emit({"type": "ready", "protocol": 1})
    try:
        while True:
            line = sys.stdin.buffer.readline(65_537)
            if not line: break
            if len(line) > 65_536: return 2
            try: command = COMMANDS.validate_json(line)
            except ValueError: return 2
            continuing = bridge.accept(command)
            command, line = None, b""
            if not continuing: break
    finally:
        with bridge.lock:
            if bridge.active: bridge.active[1].cancelled.set()
    return 0
