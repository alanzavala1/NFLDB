import io
import json
import threading

import pytest

from nfldb_agent.bridge import Bridge, Run, Token, Cancel, COMMANDS
from nfldb_agent.control import Control, ResearchError


def request(run="run-1"):
    return Run(type="run", runId=run, sessionId="session-1", newSession=True,
               model="fixture-model", question="fixture question")


def test_token_is_correlated_to_a_run_and_not_echoed_to_stdout():
    output = io.StringIO(); bridge = Bridge(output=output)
    control = Control(); values = []
    started = threading.Event()
    original = bridge.emit
    def emit(message): original(message); started.set()
    bridge.emit = emit
    thread = threading.Thread(target=lambda: values.append(bridge.token(request(), control)))
    thread.start(); assert started.wait(2)
    token_request = json.loads(output.getvalue().splitlines()[0])
    bridge.accept(Token(type="token", runId="other", requestId=token_request["requestId"], accessToken="wrong-fixture-secret"))
    assert values == []
    bridge.accept(Token(type="token", runId="run-1", requestId=token_request["requestId"], accessToken="fixture-secret"))
    thread.join(2)
    assert values == ["fixture-secret"]
    assert "fixture-secret" not in output.getvalue()
    assert bridge.pending_tokens == {}


def test_cancel_releases_a_waiting_token_request():
    output = io.StringIO(); bridge = Bridge(output=output)
    control = Control(); bridge.active = ("run-1", control)
    errors = []
    def wait():
        try: bridge.token(request(), control)
        except ResearchError as error: errors.append(error.code)
    thread = threading.Thread(target=wait); thread.start()
    bridge.accept(Cancel(type="cancel", runId="run-1")); thread.join(2)
    assert errors == ["cancelled"]
    assert bridge.pending_tokens == {}


def test_terminal_event_marks_worker_idle_before_parent_observes_completion():
    bridge = Bridge(output=io.StringIO()); bridge.active = ("run-1", Control())
    states = []
    bridge.emit = lambda message: states.append(bridge.active)
    bridge.finish("run-1", {"type": "result"})
    assert states == [None]


@pytest.mark.parametrize("payload", [
    {"type": "run", "runId": "r", "sessionId": "s", "newSession": True, "model": "m", "question": "q", "api_key": "not-permitted"},
    {"type": "token", "runId": "r", "requestId": "s", "accessToken": ""},
    {"type": "shell", "command": "not-permitted"},
])
def test_private_protocol_rejects_unrecognized_or_incomplete_commands(payload):
    with pytest.raises(ValueError): COMMANDS.validate_python(payload)
