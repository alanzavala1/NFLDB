"""Check frozen graph startup and cancellation without giving it a model token."""
import json
import queue
import subprocess
import threading


def verify_agent(executable, environment, cwd):
    process = subprocess.Popen([str(executable), "--bridge"], cwd=cwd, env=environment,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8")
    messages = queue.Queue()
    def read():
        try:
            for line in process.stdout:
                if len(line) > 65_536: raise ValueError("Oversized protocol output")
                messages.put(json.loads(line))
        except Exception: messages.put({"type": "reader_failed"})
        finally: messages.put({"type": "eof"})
    threading.Thread(target=read, daemon=True).start()
    def send(message):
        process.stdin.write(json.dumps(message) + "\n"); process.stdin.flush()
    def receive(kind):
        for _ in range(10):
            message = messages.get(timeout=30)
            if message["type"] == kind: return message
            if message["type"] != "progress": raise RuntimeError(f"Unexpected protocol event: {message.get('type')}")
        raise RuntimeError("Protocol event limit")
    try:
        if receive("ready").get("protocol") != 1: raise RuntimeError("Unknown agent protocol")
        run = {"type": "run", "runId": "packaging-check", "sessionId": "fixture-session", "newSession": True,
               "model": "unused-no-token", "question": "Read the fixture"}
        send(run)
        request = receive("token_request")
        if request.get("runId") != run["runId"]: raise RuntimeError("Unexpected token request owner")
        # Intentionally never supply a credential: no model request can be made.
        send({"type": "cancel", "runId": run["runId"]})
        if receive("failed").get("code") != "cancelled": raise RuntimeError("Cancellation was not acknowledged")
        send({**run, "runId": "followup-check", "newSession": False})
        if receive("failed").get("code") != "session_expired": raise RuntimeError("Cancelled turn was committed")
        send({"type": "shutdown"})
        process.stdin.close()
        if process.wait(timeout=10) != 0: raise RuntimeError("Worker did not exit cleanly")
        return {"protocol": 1, "startup": "passed", "cancellation": "passed", "partial_history": "not_committed", "model_requests": 0}
    finally:
        if process.poll() is None: process.kill(); process.wait(timeout=10)
        process.stdout.close(); process.stderr.close()
