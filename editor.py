"""Author explicit limb bones in an isolated PSD2Live 3.6.7 headless project."""

from contextlib import contextmanager
import os
import shutil
import json
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, build_opener, ProxyHandler
import uuid


def editor_path():
    value = os.environ.get("PSD2LIVE_EXE") or shutil.which("PSD2Live.exe")
    if not value or not Path(value).is_file():
        raise FileNotFoundError("Specify --editor or set PSD2LIVE_EXE to PSD2Live.exe")
    return Path(value).resolve()


@contextmanager
def isolated_editor():
    opener = build_opener(ProxyHandler({}))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_urlsafe(32)
    with TemporaryDirectory(prefix="cubism-bones-") as storage:
        proc = subprocess.Popen(
            [
                editor_path(),
                "mcp",
                "--port",
                str(port),
                "--token",
                token,
                "--store",
                storage,
                "--profile",
                "full",
            ],
            env={k: v for k, v in os.environ.items() if k.upper() not in {"NB3_API_KEY", "PLANNER_API_KEY"}},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        state = {"session": None, "id": 0}

        def rpc(method, params=None, notify=False):
            state["id"] += 1
            message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            if not notify:
                message["id"] = state["id"]
            headers = {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            if state["session"]:
                headers["Mcp-Session-Id"] = state["session"]
                headers["MCP-Protocol-Version"] = "2025-03-26"
            req = Request(f"http://127.0.0.1:{port}/mcp", data=json.dumps(message).encode(), headers=headers)
            with opener.open(req, timeout=90) as response:
                state["session"] = response.headers.get("Mcp-Session-Id", state["session"])
                data = response.read().decode()
            if notify:
                return
            if data.startswith("event:") or data.startswith("data:"):
                data = next(row[5:].strip() for row in data.splitlines() if row.startswith("data:"))
            parsed = json.loads(data)
            if "error" in parsed:
                raise RuntimeError(parsed["error"])
            return parsed["result"]

        try:
            for _ in range(80):
                if proc.poll() is not None:
                    raise RuntimeError("PSD2Live MCP quit during startup")
                try:
                    rpc(
                        "initialize",
                        {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "Live2D-local-study", "version": "1"},
                        },
                    )
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("PSD2Live MCP did not start")
            rpc("notifications/initialized", notify=True)
            yield rpc
        finally:
            proc.terminate()
            proc.wait(timeout=15)


def tool(rpc, operation_name, **request):
    result = rpc("tools/call", {"name": operation_name, "arguments": {"request": request}})
    if result.get("isError"):
        raise RuntimeError(result["content"])
    if "structuredContent" in result:
        return result["structuredContent"]
    text = result["content"][0]["text"]
    try:
        return json.loads(text)
    except ValueError:
        return text


def inspect_all(rpc, scope):
    items = []
    while True:
        batch = tool(rpc, "workspace_inspect", scope=scope, offset=len(items), limit=64)["data"]["items"]
        if items and batch and batch[0] == items[0]:
            raise RuntimeError(f"Editor did not advance the {scope} page")
        items.extend(batch)
        if len(batch) < 64:
            return items


def perform(rpc, operation, **args):
    state = tool(rpc, "workspace_inspect", scope="project")["data"]
    result = tool(
        rpc,
        operation,
        project_id=state["project_id"],
        state=state["state"],
        request_id=uuid.uuid4().hex,
        **args,
    )
    if not result.get("ok"):
        raise RuntimeError(result)
    data = result.get("data", {})
    job = data.get("id") if "terminal" in data else None
    if job:
        for _ in range(20):
            result = tool(rpc, "job_wait", id=job, timeout_ms=30000)
            data = result.get("data", {})
            if data.get("terminal"):
                if data.get("status") != "completed":
                    raise RuntimeError(result)
                break
        else:
            raise TimeoutError(operation)
    return result
