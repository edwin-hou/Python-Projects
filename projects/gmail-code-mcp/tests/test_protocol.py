"""Real subprocess plus official SDK schema validation, without network sockets."""
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp import types

from gmail_code_mcp.stdio import handle


def test_stdio_discovery_and_unconfigured_status(tmp_path):
    requests = [
        ("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"}}),
        ("tools/list", {}),
        ("tools/call", {"name": "gmail_code_status", "arguments": {}}),
        ("tools/call", {"name": "get_gmail_verification_codes", "arguments": {"sender": "example.com"}}),
        ("server/discover", {}),
    ]
    frames = [{"jsonrpc": "2.0", "id": i, "method": name, "params": params}
              for i, (name, params) in enumerate(requests)]
    frames.insert(1, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    process = subprocess.run([sys.executable, "-m", "gmail_code_mcp", "serve"],
        input="".join(json.dumps(frame) + "\n" for frame in frames), text=True,
        capture_output=True, cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "LOCALAPPDATA": str(tmp_path)}, timeout=20)
    assert process.returncode == 0, process.stderr
    assert process.stderr == ""
    replies = [json.loads(line) for line in process.stdout.splitlines()]
    assert len(replies) == 5
    initialized = types.InitializeResult.model_validate(replies[0]["result"])
    assert initialized.protocol_version == "2025-06-18"
    listing = types.ListToolsResult.model_validate(replies[1]["result"])
    assert {tool.name for tool in listing.tools} == {"gmail_code_status", "get_gmail_verification_codes"}
    assert all(tool.annotations.read_only_hint for tool in listing.tools)
    status = types.CallToolResult.model_validate(replies[2]["result"])
    assert status.structured_content["authorization_saved"] is False
    missing = types.CallToolResult.model_validate(replies[3]["result"])
    assert missing.is_error
    assert "not connected" in missing.structured_content["error"]
    assert types.DiscoverResult.model_validate(replies[4]["result"]).supported_versions


def test_invalid_rpc_and_tool_arguments():
    assert handle([1, 2])["error"]["code"] == -32600
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    reply = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "get_gmail_verification_codes", "arguments":
                   {"sender": "example.com", "minutes": True}}})
    assert reply["error"]["code"] == -32602
