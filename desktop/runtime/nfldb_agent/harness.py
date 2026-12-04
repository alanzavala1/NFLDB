"""Bounded Python-owned graph and in-memory follow-ups for the connection proof."""
from copy import deepcopy
import json
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context

from nfldb_agent.control import Control, ResearchError
from nfldb_agent.tools import execute, fixture_evidence, source_id


MAX_HISTORY_BYTES = 100_000


class State(TypedDict):
    history: list[dict]
    pending: list[dict]
    evidence: list[dict]
    text: str
    model_calls: int
    tool_calls: int
    usage: dict | None
    seen_calls: list[str]


def history_size(history):
    return len(json.dumps(history, ensure_ascii=False).encode("utf-8"))


class Harness:
    def __init__(self, reader=fixture_evidence, source=source_id):
        self.sessions = {}
        self.reader, self.source = reader, source

    def ask(self, *, session_id: str, new_session: bool, model: str, question: str,
            adapter, control: Control, progress=lambda stage: None):
        control.check()
        prior = self.sessions.get(session_id)
        current_source = self.source()
        if not new_session and prior is None:
            raise ResearchError("session_expired")
        if new_session and (prior is not None or len(self.sessions) >= 4):
            raise ResearchError("session_limit")
        if prior and (prior["model"] != model or prior["source"] != current_source):
            raise ResearchError("session_changed")
        history = deepcopy(prior["history"]) if prior else []
        history.append({"role": "user", "content": question})
        if history_size(history) > MAX_HISTORY_BYTES:
            raise ResearchError("context_limit")

        def model_node(state: State):
            control.check()
            if state["model_calls"] >= 3:
                raise ResearchError("call_limit")
            progress("model")
            response = adapter.complete(model, state["history"])
            updated = state["history"] + response.output
            if history_size(updated) > MAX_HISTORY_BYTES:
                raise ResearchError("context_limit")
            usage = None if state["usage"] is None or response.usage is None else {
                key: state["usage"][key] + response.usage[key] for key in state["usage"]}
            return {"history": updated, "pending": [item for item in response.output if item.get("type") == "function_call"],
                    "text": response.text, "model_calls": state["model_calls"] + 1, "usage": usage}

        def tool_node(state: State):
            history, evidence, seen = list(state["history"]), list(state["evidence"]), list(state["seen_calls"])
            count = state["tool_calls"]
            for call in state["pending"]:
                control.check()
                count += 1
                if count > 2:
                    raise ResearchError("call_limit")
                call_id = call.get("call_id")
                if not isinstance(call_id, str) or not call_id or len(call_id) > 256 or call_id in seen:
                    raise ResearchError("invalid_tool_call")
                seen.append(call_id)
                progress("tool")
                output, proof = execute(call, self.reader)
                control.check()
                if proof and all(item["id"] != proof["id"] for item in evidence):
                    evidence.append(proof)
                history.append({"type": "function_call_output", "call_id": call_id,
                                "output": json.dumps(output, allow_nan=False)})
            if history_size(history) > MAX_HISTORY_BYTES:
                raise ResearchError("context_limit")
            return {"history": history, "evidence": evidence, "tool_calls": count, "seen_calls": seen, "pending": []}

        graph = StateGraph(State)
        graph.add_node("model", model_node); graph.add_node("tools", tool_node)
        graph.add_edge(START, "model")
        graph.add_conditional_edges("model", lambda value: "tools" if value["pending"] else END)
        graph.add_edge("tools", "model")
        initial: State = {"history": history, "pending": [], "evidence": deepcopy(prior["evidence"]) if prior else [],
                          "text": "", "model_calls": 0, "tool_calls": 0,
                          "seen_calls": [item["call_id"] for item in history if item.get("type") == "function_call"],
                          "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}}
        # Explicitly suppress any global/environment LangSmith tracing configuration.
        with tracing_context(enabled=False):
            result = graph.compile().invoke(initial, config={"recursion_limit": 10})
        control.check()
        if not result["text"] or len(result["text"]) > 8_000:
            raise ResearchError("empty_answer")
        if self.source() != current_source:
            raise ResearchError("session_changed")
        # Commit only a complete successful turn. Interrupted tool protocols never become history.
        self.sessions[session_id] = {"history": result["history"], "evidence": result["evidence"],
                                     "model": model, "source": current_source}
        return {"sessionId": session_id, "text": result["text"], "evidence": result["evidence"],
                "modelCalls": result["model_calls"], "toolCalls": result["tool_calls"], "usage": result["usage"]}
