from copy import deepcopy
import json
import threading

import pytest

from nfldb_agent.control import Control, ResearchError
from nfldb_agent.harness import Harness
from nfldb_agent.model import Completion


PROOF = {"id": "a" * 64, "source": "synthetic receiving fixture", "sourceId": "b" * 64,
         "query": "independent fixture query", "rows": [
             {"player_id": "receiver-a", "targets": 10, "receptions": 2, "receiving_yards": 40, "catch_rate_pct": 20},
             {"player_id": "receiver-b", "targets": 4, "receptions": 3, "receiving_yards": 24, "catch_rate_pct": 75}]}


def tool(call_id="call-a", **changes):
    return {"type": "function_call", "namespace": "football", "name": "receiving_totals",
            "arguments": "{}", "call_id": call_id, **changes}


def answer(text="20% from 2 catches / 10 targets"):
    return Completion([{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}], text)


class Script:
    def __init__(self, *responses):
        self.responses, self.inputs = list(responses), []

    def complete(self, model, history):
        self.inputs.append(deepcopy(history))
        value = self.responses.pop(0)
        if isinstance(value, Exception): raise value
        return value


def harness(reader=lambda: PROOF):
    return Harness(reader=reader, source=lambda: "fixture-source")


def ask(agent, adapter, new=True, session="session", control=None, question="What was receiver-a's catch rate?"):
    return agent.ask(session_id=session, new_session=new, model="fixture-model", question=question,
                     adapter=adapter, control=control or Control())


def test_graph_runs_a_real_tool_step_and_followup_receives_full_protocol_history():
    agent = harness()
    reasoning = {"type": "reasoning", "id": "reason-1", "summary": [], "encrypted_content": "fixture-encrypted-state"}
    model = Script(Completion([reasoning, tool()], ""), answer(), answer("40 receiving yards"))
    first = ask(agent, model)
    assert (first["modelCalls"], first["toolCalls"], first["evidence"]) == (2, 1, [PROOF])
    tool_output = model.inputs[1][-1]
    assert tool_output["type"] == "function_call_output"
    assert tool_output["call_id"] == "call-a"
    assert json.loads(tool_output["output"])["rows"][0]["catch_rate_pct"] == 20
    followup = ask(agent, model, new=False, question="And how many receiving yards did he have?")
    assert followup["text"] == "40 receiving yards"
    assert followup["toolCalls"] == 0
    assert followup["evidence"] == [PROOF]
    assert reasoning in model.inputs[2]
    assert model.inputs[2][-1]["content"] == "And how many receiving yards did he have?"


@pytest.mark.parametrize("change,code", [({"namespace": "other"}, "unsupported_tool"),
    ({"name": "read_file"}, "unsupported_tool"), ({"arguments": '{"sql":"DROP TABLE"}'}, "invalid_arguments"),
    ({"arguments": "{"}, "invalid_arguments")])
def test_invalid_tool_requests_do_not_run_queries_and_are_not_empty_data(change, code):
    reads = []
    agent = harness(lambda: reads.append(True))
    model = Script(Completion([tool(**change)], ""), answer("That tool request is unavailable."))
    result = ask(agent, model)
    assert reads == [] and result["evidence"] == []
    assert json.loads(model.inputs[1][-1]["output"]) == {"error": {"code": code}}


def test_repeated_calls_hit_bounded_limits_and_failed_turn_does_not_commit():
    agent = harness()
    model = Script(*(Completion([tool(f"call-{i}")], "") for i in range(3)))
    with pytest.raises(ResearchError, match="call_limit"): ask(agent, model)
    assert agent.sessions == {}


def test_duplicate_tool_call_ids_are_rejected():
    agent = harness()
    with pytest.raises(ResearchError, match="invalid_tool_call"):
        ask(agent, Script(Completion([tool(), tool()], "")))
    assert agent.sessions == {}


def test_failure_preserves_the_last_successful_conversation():
    agent = harness()
    ask(agent, Script(answer("First completed answer")))
    before = deepcopy(agent.sessions)
    with pytest.raises(ResearchError, match="stream_interrupted"):
        ask(agent, Script(ResearchError("stream_interrupted")), new=False)
    assert agent.sessions == before


def test_cancellation_before_a_turn_never_calls_the_model():
    control = Control(); control.cancelled.set()
    model = Script(answer())
    with pytest.raises(ResearchError, match="cancelled"): ask(harness(), model, control=control)
    assert model.inputs == []


def test_expired_or_changed_session_is_explicit_and_account_processes_do_not_share_history():
    first, second = harness(), harness()
    ask(first, Script(answer()))
    with pytest.raises(ResearchError, match="session_expired"): ask(second, Script(answer()), new=False)
    first.source = lambda: "new-source"
    with pytest.raises(ResearchError, match="session_changed"): ask(first, Script(answer()), new=False)


def test_context_and_session_limits_fail_before_calling_a_model():
    agent = harness()
    for index in range(4): ask(agent, Script(answer()), session=str(index))
    with pytest.raises(ResearchError, match="session_limit"): ask(agent, Script(answer()), session="fifth")
    agent.sessions["0"]["history"] = [{"role": "user", "content": "x" * 100_001}]
    model = Script(answer())
    with pytest.raises(ResearchError, match="context_limit"): ask(agent, model, new=False, session="0")
    assert model.inputs == []


def test_fixture_aggregation_uses_actual_packaged_tool():
    from nfldb_agent.tools import fixture_evidence
    evidence = fixture_evidence()
    assert evidence["rows"] == PROOF["rows"]
    assert len(evidence["sourceId"]) == 64
