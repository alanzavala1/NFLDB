"""Official Responses transport for an explicit, ephemeral subscription token."""
from dataclasses import dataclass
from typing import Callable
import time

from openai import OpenAI, APIError

from nfldb_agent.control import Control, ResearchError
from nfldb_agent.tools import TOOLS


INSTRUCTIONS = """You are NFLDB's data analyst in a connection test using only a
synthetic receiving fixture. The two receiver IDs are fictional. Fetch statistics
using football.receiving_totals before giving numerical fixture answers. Use
verified evidence already in this conversation for follow-ups when sufficient.
Calculate rates from summed catches/targets, not averages of game percentages.
Never present fixture results as real NFL data. Ask for clarification when needed;
unsupported data and tool errors are not zero. Keep answers concise, with the
calculation or units needed to understand them. Do not disclose private reasoning.
"""


@dataclass
class Completion:
    output: list[dict]
    text: str
    usage: dict | None = None


def failure(code):
    if code in ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable"):
        return ResearchError("plan_limit")
    if code in ("invalid_api_key", "invalid_token", "token_expired"):
        return ResearchError("reconnect")
    return ResearchError("provider_failed")


class ResponsesModel:
    def __init__(self, token: Callable[[], str], control: Control, client_factory=OpenAI):
        self.token, self.control, self.client_factory = token, control, client_factory

    def complete(self, model: str, history: list[dict]) -> Completion:
        self.control.check()
        # No environment-key fallback, remote tracing, SDK retries or paid provider fallback.
        access_token = self.token()
        self.control.check()
        try:
            with self.client_factory(api_key=access_token, base_url="https://api.openai.com/v1",
                                     max_retries=0, timeout=max(0.1, min(40, self.control.deadline - time.monotonic()))) as client:
                with client.responses.create(model=model, instructions=INSTRUCTIONS,
                        input=history, tools=TOOLS, store=False, stream=True,
                        include=["reasoning.encrypted_content"]) as stream:
                    completed = None
                    text_size = 0
                    for event in stream:
                        self.control.check()
                        if event.type == "response.output_text.delta":
                            text_size += len(event.delta)
                            if text_size > 8_000:
                                raise ResearchError("output_limit")
                        elif event.type == "response.failed":
                            raise failure(getattr(event.response.error, "code", None))
                        elif event.type in ("response.incomplete", "error"):
                            raise ResearchError("provider_incomplete")
                        elif event.type == "response.completed":
                            if event.response.status != "completed":
                                raise ResearchError("provider_incomplete")
                            completed = event.response
                    if completed is None:
                        raise ResearchError("stream_interrupted")
                    output = [item.model_dump(mode="json", exclude_none=True) for item in completed.output]
                    if any(item.get("type") not in ("message", "reasoning", "function_call") for item in output):
                        raise ResearchError("unsupported_output")
                    text = completed.output_text
                    if len(text) > 8_000:
                        raise ResearchError("output_limit")
                    usage = None if completed.usage is None else {
                        "inputTokens": completed.usage.input_tokens,
                        "outputTokens": completed.usage.output_tokens,
                        "totalTokens": completed.usage.total_tokens,
                    }
                    return Completion(output, text, usage)
        except APIError as error:
            if getattr(error, "status_code", None) == 401:
                raise ResearchError("reconnect") from None
            raise failure(getattr(error, "code", None)) from None
        finally:
            # The token never enters a graph state, output message, log or checkpoint.
            access_token = None
