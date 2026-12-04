import json

import httpx
from openai import OpenAI
import pytest

from nfldb_agent.control import Control, ResearchError
from nfldb_agent.model import ResponsesModel


def event(kind, response=None, **values):
    return {"type": kind, "sequence_number": 1, **({"response": response} if response else {}), **values}


def completed(status="completed", error=None):
    return {"id": "response-fixture", "object": "response", "created_at": 1,
            "status": status, "model": "fixture-model", "error": error,
            "output": [{"type": "message", "id": "message-fixture", "role": "assistant", "status": "completed",
                        "content": [{"type": "output_text", "text": "Verified fixture answer", "annotations": []}]}],
            "usage": {"input_tokens": 12, "output_tokens": 4, "total_tokens": 16}}


def adapter(events, requests, control=None):
    def handle(request):
        assert request.url == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer fixture-ephemeral-token"
        requests.append(json.loads(request.content))
        data = "".join(f"event: {item['type']}\ndata: {json.dumps(item)}\n\n" for item in events)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=data)
    return ResponsesModel(lambda: "fixture-ephemeral-token", control or Control(),
        client_factory=lambda **options: OpenAI(**options, http_client=httpx.Client(transport=httpx.MockTransport(handle))))


def test_real_sdk_sends_explicit_token_and_subscription_supported_fields(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-use-an-environment-key")
    requests = []
    output = adapter([event("response.completed", completed())], requests).complete("fixture-model", [{"role": "user", "content": "fixture question"}])
    assert output.text == "Verified fixture answer"
    assert output.usage == {"inputTokens": 12, "outputTokens": 4, "totalTokens": 16}
    assert requests[0]["store"] is False and requests[0]["stream"] is True
    assert requests[0]["tools"][0]["type"] == "namespace"
    assert set(requests[0]) == {"model", "instructions", "input", "tools", "store", "stream", "include"}


@pytest.mark.parametrize("events,code", [
    ([event("response.output_text.delta", delta="partial", item_id="m", output_index=0, content_index=0)], "stream_interrupted"),
    ([event("response.incomplete", completed("incomplete"))], "provider_incomplete"),
    ([event("response.failed", completed("failed", {"code": "subscription_sharing_usage_limit_exceeded", "message": "fixture limit"}))], "plan_limit"),
    ([event("response.failed", completed("failed", {"code": "subscription_sharing_usage_unavailable", "message": "fixture unavailable"}))], "plan_limit"),
])
def test_partial_or_limited_streams_are_never_success(events, code):
    with pytest.raises(ResearchError, match=code): adapter(events, []).complete("fixture-model", [])


def test_output_bound_stops_stream_instead_of_accepting_an_unbounded_answer():
    events = [event("response.output_text.delta", delta="x" * 8001, item_id="m", output_index=0, content_index=0)]
    with pytest.raises(ResearchError, match="output_limit"): adapter(events, []).complete("fixture-model", [])
