"""One fixture tool for the connection test, not a production SQL interface."""
import hashlib
import json
from pathlib import Path

from runtime_check import HERE, QUERY, check


TOOLS = [{"type": "namespace", "name": "football",
          "description": "Read-only analytics for a synthetic receiving test fixture.",
          "tools": [{"type": "function", "name": "receiving_totals", "strict": True,
                     "description": "Return both fixture receivers' total targets, catches, yards and weighted catch rates. These are synthetic players, not real NFL statistics.",
                     "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}]}]


def source_id():
    return hashlib.sha256((Path(HERE) / "fixtures/receiving.sql").read_bytes()).hexdigest()


def fixture_evidence():
    result = check("aggregate")
    return {"id": hashlib.sha256((source_id() + QUERY).encode()).hexdigest(),
            "source": "synthetic receiving fixture", "sourceId": source_id(),
            "query": QUERY, "rows": result["rows"]}


def execute(call: dict, reader=fixture_evidence):
    if call.get("namespace") != "football" or call.get("name") != "receiving_totals":
        return {"error": {"code": "unsupported_tool"}}, None
    try:
        arguments = call["arguments"]
        if not isinstance(arguments, str) or len(arguments) > 512 or json.loads(arguments) != {}:
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return {"error": {"code": "invalid_arguments"}}, None
    evidence = reader()
    return evidence, evidence
