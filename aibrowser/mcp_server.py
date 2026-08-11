"""MCP server: exposes the terminal browser to any MCP-capable AI agent.

This lets opencode, Claude Desktop, or any MCP client fully control the
browser: navigate, read pages, fill forms, log in, submit, manage cookies.

Implements the MCP stdio transport (newline-delimited JSON-RPC) by hand so
it has zero native dependencies — installs and runs anywhere, including
Termux on Android.

Run it directly (stdio transport):
    python mcp_server.py

Or register it in opencode.json as:
    "mcp": { "aibrowser": { "type": "local", "command": ["python3", "/path/to/mcp_server.py"] } }
"""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import Browser  # noqa: E402

PROTOCOL_VERSION = "2025-06-18"

browser = Browser()


def _wrap_result(text: str) -> dict:
    """Format a tool result as an MCP tool call result."""
    return {"content": [{"type": "text", "text": text}], "isError": False}


def _wrap_error(msg: str) -> dict:
    return {"content": [{"type": "text", "text": msg}], "isError": True}


# ------------------------------------------------------------------ tools
# Each tool is a plain function; the tools/list schema is generated from it.
def navigate(url: str, wait: float = 1.0) -> str:
    """Open a URL in the browser, then return a text snapshot of the page (title, text, links, forms)."""
    try:
        return _wrap_result(browser.navigate(url, wait=wait))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"navigate failed: {e}")


def read_page(raw: bool = False) -> str:
    """Return the current page as text: title, URL, visible text, numbered LINKS and numbered FORMS with fields."""
    return _wrap_result(browser.read_page(raw=raw))


def list_links() -> str:
    """List all links on the current page with their indices and targets."""
    return _wrap_result(browser.list_links())


def list_forms() -> str:
    """List all forms with their fields, types, names and indices for addressing."""
    return _wrap_result(browser.list_forms())


def click(target: str) -> str:
    """Click a link: by its index number ('3') or by text or URL fragment contained in the link."""
    try:
        return _wrap_result(browser.click(target))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"click failed: {e}")


def fill(target: str, value: str) -> str:
    """Fill a form field with text. target is 'form.field' index pair like '1.2', or field name/id/placeholder."""
    return _wrap_result(browser.fill(target, value))


def submit(form: str = "1") -> str:
    """Submit a form (by index, default 1). Returns the page that results (login, search, signup...)."""
    try:
        return _wrap_result(browser.submit(form))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"submit failed: {e}")


def back() -> str:
    """Go back one page in history."""
    return _wrap_result(browser.back())


def forward() -> str:
    """Go forward one page in history."""
    return _wrap_result(browser.forward())


def reload_page() -> str:
    """Reload the current page."""
    return _wrap_result(browser.reload())


def history() -> str:
    """Show the browser history, marking the current position."""
    return _wrap_result(browser.history_summary())


def get_cookies() -> str:
    """Show all cookies in the session (e.g. session tokens after login)."""
    return _wrap_result(browser.get_cookies())


def set_cookie(name: str, value: str, domain: str = "") -> str:
    """Manually set a cookie (name, value, optional domain)."""
    return _wrap_result(browser.set_cookie(name, value, domain))


def clear_cookies() -> str:
    """Clear all cookies (logs out of everything)."""
    return _wrap_result(browser.clear_cookies())


def get_url() -> str:
    """Return the current URL."""
    return _wrap_result(browser.get_url())


def get_title() -> str:
    """Return the current page title."""
    return _wrap_result(browser.get_title())


def wait(seconds: float) -> str:
    """Wait a number of seconds (useful after navigations or before reading a page)."""
    return _wrap_result(browser.wait(seconds))


TOOLS: list[dict] = []
for _fn in (navigate, read_page, list_links, list_forms, click, fill, submit,
            back, forward, reload_page, history, get_cookies, set_cookie,
            clear_cookies, get_url, get_title, wait):
    sig = inspect.signature(_fn)
    properties: dict = {}
    required: list[str] = []
    for name, p in sig.parameters.items():
        t = p.annotation
        if t is str:
            jt: str = "string"
        elif t is float:
            jt = "number"
        elif t is bool:
            jt = "boolean"
        else:
            jt = "string"
        if t not in (str, float, bool):
            jt = "string"
        properties[name] = {"type": jt}
        if p.default is inspect.Parameter.empty:
            required.append(name)
        elif isinstance(p.default, (str, int, float, bool)):
            properties[name]["default"] = p.default
    TOOLS.append({
        "name": _fn.__name__,
        "description": _fn.__doc__ or "",
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    })


# -------------------------------------------------------------- protocol
def _send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def _reply(msg: dict, result: dict | None = None, error: dict | None = None) -> None:
    _send({"jsonrpc": "2.0", "id": msg.get("id"), "result": result, **({"error": error} if error else {})})


def _handle(msg: dict) -> None:
    method = msg.get("method")
    params = msg.get("params") or {}
    rid = msg.get("id")

    if method == "initialize":
        client_ver = (params.get("protocolVersion") or PROTOCOL_VERSION)
        _reply(msg, {
            "protocolVersion": client_ver,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "ai-browser", "version": "0.1.0"},
        })
    elif method == "notifications/initialized":
        pass  # no reply needed
    elif method == "notifications/cancelled":
        pass
    elif method == "ping":
        _reply(msg, {})
    elif method == "tools/list":
        _reply(msg, {"tools": TOOLS})
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = next((t["name"] for t in TOOLS if t["name"] == name), None)
        if fn is None:
            _reply(msg, None, {"code": -32601, "message": f"Unknown tool: {name}"})
            return
        func = globals()[fn]
        try:
            _send({"jsonrpc": "2.0", "id": rid, "result": func(**args)})
        except TypeError as e:
            _reply(msg, None, {"code": -32602, "message": f"Invalid arguments for {name}: {e}"})
        except Exception as e:  # noqa: BLE001
            _reply(msg, None, {"code": -32000, "message": f"{name} crashed: {e}"})
    else:
        if rid is not None:
            _reply(msg, None, {"code": -32601, "message": f"Method not found: {method}"})


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        try:
            _handle(msg)
        except Exception as e:  # noqa: BLE001
            if msg.get("id") is not None:
                _reply(msg, None, {"code": -32000, "message": f"server error: {e}"})


if __name__ == "__main__":
    main()