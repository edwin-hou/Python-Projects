"""Serial stdio transport using official MCP models; no local network listener."""
from __future__ import annotations

import inspect
import json
import sys

from mcp import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .server import INSTRUCTIONS, get_gmail_verification_codes, gmail_code_status

VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
MAX_REQUEST = 64 * 1024


class StatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile: str = Field(default="default", min_length=1, max_length=40,
                         pattern=r"^[a-zA-Z0-9_-]+$")


class LookupArgs(StatusArgs):
    sender: str = Field(min_length=3, max_length=254,
                        description="One expected sender email address or domain.")
    minutes: int = Field(default=10, ge=1, le=30)
    limit: int = Field(default=3, ge=1, le=5)
    subject_contains: str | None = Field(default=None, min_length=1, max_length=120,
        description="Optional literal subject substring, e.g. Stripe for a Greenhouse sender.")


TOOLS = {"gmail_code_status": (gmail_code_status, StatusArgs),
         "get_gmail_verification_codes": (get_gmail_verification_codes, LookupArgs)}


def dump(model) -> dict:
    return model.model_dump(by_alias=True, exclude_none=True)


def capabilities():
    return types.ServerCapabilities(tools=types.ToolsCapability(list_changed=False))


def dispatch(method: str, params: dict) -> dict:
    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in VERSIONS else "2025-11-25"
        return dump(types.InitializeResult(protocol_version=version, capabilities=capabilities(),
            server_info=types.Implementation(name="gmail-code-mcp", version="0.1.0"),
            instructions=INSTRUCTIONS))
    if method == "server/discover":
        return dump(types.DiscoverResult(supported_versions=VERSIONS,
                                         capabilities=capabilities(), instructions=INSTRUCTIONS))
    if method == "ping":
        return {}
    if method == "tools/list":
        definitions = []
        for name, (fn, schema) in TOOLS.items():
            definitions.append(types.Tool(name=name, description=inspect.getdoc(fn),
                input_schema=schema.model_json_schema(),
                annotations=types.ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                                  idempotent_hint=True, open_world_hint=True)))
        return dump(types.ListToolsResult(tools=definitions))
    if method == "tools/call":
        name = params.get("name")
        if name not in TOOLS:
            raise ValueError("Unknown tool.")
        fn, schema = TOOLS[name]
        arguments = schema.model_validate(params.get("arguments", {})).model_dump()
        result = fn(**arguments)
        return dump(types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(result))],
            structured_content=result, is_error="error" in result))
    raise LookupError("Method not found.")


def handle(request) -> dict | None:
    request_id = request.get("id") if isinstance(request, dict) else None
    if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or
            not isinstance(request.get("method"), str) or
            ("id" in request and type(request_id) not in (str, int))):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request."}}
    if "id" not in request:
        return None
    params = request.get("params", {})
    if not isinstance(params, dict):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Invalid params."}}
    try:
        return {"jsonrpc": "2.0", "id": request_id, "result": dispatch(request["method"], params)}
    except (ValueError, TypeError, ValidationError):
        code, message = -32602, "Invalid tool or parameters. Check the tool's input schema."
    except LookupError:
        code, message = -32601, "Method not found."
    except Exception:
        code, message = -32603, "Internal error. Check local setup."
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def run() -> None:
    incoming, outgoing = sys.stdin.buffer, sys.stdout.buffer
    while True:
        line = incoming.readline(MAX_REQUEST + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST:
            while line and not line.endswith(b"\n"):
                line = incoming.readline(MAX_REQUEST + 1)
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32600, "message": "Request too large."}}
        elif not line.strip():
            continue
        else:
            try:
                response = handle(json.loads(line))
            except (ValueError, UnicodeError):
                response = {"jsonrpc": "2.0", "id": None,
                            "error": {"code": -32700, "message": "Parse error."}}
        if response is not None:
            outgoing.write(json.dumps(response, ensure_ascii=True).encode("ascii") + b"\n")
            outgoing.flush()
