"""MCP server: exposes the terminal browser to any MCP-capable AI agent.

This lets opencode, Claude Desktop, or any MCP client fully control the
browser: navigate, read pages, fill forms, log in, sign up, manage cookies,
handle 2FA, generate emails, store credentials, download files, and replay
whole processes.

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

# --- navigation & reading ------------------------------------------------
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


def check(target: str) -> str:
    """Check a checkbox or select a radio by 'form.field' index or name/id."""
    return _wrap_result(browser.check(target))


def select(target: str, value: str) -> str:
    """Choose an option in a select dropdown by 'form.field' index or name/id."""
    return _wrap_result(browser.select(target, value))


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


# --- cookies & sessions --------------------------------------------------
def get_cookies() -> str:
    """Show all cookies in the session (e.g. session tokens after login)."""
    return _wrap_result(browser.get_cookies())


def set_cookie(name: str, value: str, domain: str = "") -> str:
    """Manually set a cookie (name, value, optional domain)."""
    return _wrap_result(browser.set_cookie(name, value, domain))


def clear_cookies() -> str:
    """Clear all cookies (logs out of everything)."""
    return _wrap_result(browser.clear_cookies())


# --- state ---------------------------------------------------------------
def get_url() -> str:
    """Return the current URL."""
    return _wrap_result(browser.get_url())


def get_title() -> str:
    """Return the current page title."""
    return _wrap_result(browser.get_title())


def wait(seconds: float) -> str:
    """Wait a number of seconds (useful after navigations or before reading a page)."""
    return _wrap_result(browser.wait(seconds))


def find_text(query: str, limit: int = 10) -> str:
    """Search the current page's visible text for a phrase; returns snippets around matches."""
    return _wrap_result(browser.find_text(query, limit))


def wait_for_text(text: str, timeout: float = 15.0, interval: float = 0.5) -> str:
    """Reload the page until the given text appears (up to timeout seconds)."""
    return _wrap_result(browser.wait_for_text(text, timeout, interval))


def cache_stats() -> str:
    """Show page cache usage (in-memory cache for fast back/forward)."""
    return _wrap_result(browser.cache_stats())


def cache_clear() -> str:
    """Clear the in-memory page cache."""
    return _wrap_result(browser.cache_clear())


def analyze_page() -> str:
    """Analyze the current page: detect login/signup forms, CAPTCHAs, 2FA/OTP requirements."""
    return _wrap_result(browser.analyze_page())


# --- auth ----------------------------------------------------------------
def auto_login(username: str, password: str) -> str:
    """Log in like a human: auto-find the login form, fill username+password, submit. Returns resulting page."""
    try:
        return _wrap_result(browser.auto_login(username, password))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"auto_login failed: {e}")


def auto_signup(email: str, password: str, name: str = "") -> str:
    """Sign up like a human: auto-find the signup form (email field), fill email/name/password/confirm, submit."""
    try:
        return _wrap_result(browser.auto_signup(email, password, name))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"auto_signup failed: {e}")


# --- credential vault ----------------------------------------------------
def save_credentials(site: str, email: str = "", username: str = "", password: str = "") -> str:
    """Store credentials for a site in the local vault (obfuscated on disk)."""
    return _wrap_result(browser.save_credentials(site, email, username, password))


def get_credentials(domain: str) -> str:
    """Retrieve stored credentials for a domain (password decrypted for use)."""
    return _wrap_result(browser.get_credentials(domain))


def list_credentials() -> str:
    """List all stored credentials (passwords hidden)."""
    return _wrap_result(browser.list_credentials())


def delete_credentials(domain: str) -> str:
    """Delete stored credentials for a domain."""
    return _wrap_result(browser.delete_credentials(domain))


def auto_login_vault(domain: str) -> str:
    """Log in automatically using credentials stored in the vault for a domain."""
    return _wrap_result(browser.auto_login_vault(domain))


# --- disposable email ----------------------------------------------------
def email_create(domain: str = "") -> str:
    """Create a disposable email inbox (for signups that need an email address)."""
    return _wrap_result(browser.email_create(domain))


def email_messages() -> str:
    """List messages in the disposable inbox (e.g. verification emails)."""
    return _wrap_result(browser.email_messages())


def email_read(message_id: str) -> str:
    """Read the full body of a message from the disposable inbox."""
    return _wrap_result(browser.email_read(message_id))


def email_code(message_id: str, regex: str = r"\b\d{4,8}\b") -> str:
    """Extract a verification code (OTP) from a message by regex (default: 4-8 digit code)."""
    return _wrap_result(browser.email_code(message_id, regex))


# --- data ----------------------------------------------------------------
def fetch(url: str, wait: float = 0.0) -> str:
    """Fetch a URL and read its raw data (HTML, JSON API, CSV, text) with status and content-type."""
    try:
        return _wrap_result(browser.fetch(url, wait=wait))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"fetch failed: {e}")


def download(url: str, filename: str = "") -> str:
    """Download a URL's bytes to a file on disk (binary safe). Default: ~/.ai-browser/downloads/."""
    try:
        return _wrap_result(browser.download(url, filename))
    except Exception as e:  # noqa: BLE001
        return _wrap_error(f"download failed: {e}")


def save_page(filename: str = "aibrowser_latest.html") -> str:
    """Save the current page's HTML to a file on disk."""
    return _wrap_result(browser.save_page(filename))


def extract(selector: str) -> str:
    """Extract data from the current page with a CSS selector (e.g. 'table tr', 'ul li a')."""
    return _wrap_result(browser.extract(selector))


def extract_json(selector: str, attr: str = "data") -> str:
    """Extract structured data from a page as JSON (tags, text, and an attribute)."""
    return _wrap_result(browser.extract_json(selector, attr))


# --- tabs ----------------------------------------------------------------
def new_tab(url: str = "") -> str:
    """Open a new tab. Optionally navigate it to a URL. Shares login/session with other tabs."""
    return _wrap_result(browser.new_tab(url))


def switch_tab(n: str) -> str:
    """Switch to an open tab by number (1-based). Returns that tab's page."""
    return _wrap_result(browser.switch_tab(n))


def close_tab(n: str = "") -> str:
    """Close a tab by number (default: active tab)."""
    return _wrap_result(browser.close_tab(n))


def list_tabs() -> str:
    """List all open tabs, marking the active one."""
    return _wrap_result(browser.list_tabs())


# --- macros --------------------------------------------------------------
def record_start(name: str) -> str:
    """Start recording a macro: every action you take (navigate, login, signup, fetch...) is captured."""
    return _wrap_result(browser.record_start(name))


def record_stop() -> str:
    """Stop recording and save the macro."""
    return _wrap_result(browser.record_stop())


def macro_run(name: str) -> str:
    """Replay a recorded macro — a whole human process — from start to end."""
    return _wrap_result(browser.macro_run(name))


def macro_list() -> str:
    """List all recorded macros (processes)."""
    return _wrap_result(browser.macro_list())


def macro_rm(name: str) -> str:
    """Delete a recorded macro by name."""
    return _wrap_result(browser.macro_rm(name))


# --- advanced ------------------------------------------------------------
def enable_js() -> str:
    """Enable the JavaScript rendering engine (Playwright/Chromium headless)."""
    return _wrap_result(browser.enable_js())


def disable_js() -> str:
    """Disable the JavaScript engine (back to fast HTML-only mode)."""
    return _wrap_result(browser.disable_js())


def js_status() -> str:
    """Check whether the JavaScript engine is available and enabled."""
    return _wrap_result(browser.js_status())


def screenshot(filename: str = "") -> str:
    """Take a screenshot of the current page (requires JS engine)."""
    return _wrap_result(browser.screenshot(filename))


def set_proxy(proxy: str) -> str:
    """Set an HTTP/SOCKS proxy for all requests (e.g. socks5://127.0.0.1:9050). Empty string clears it."""
    return _wrap_result(browser.set_proxy(proxy))


def status() -> str:
    """Show overall browser status: JS engine, proxy, tabs, vault, email."""
    return _wrap_result(browser.status())


TOOLS: list[dict] = []
for _fn in (
    navigate, read_page, list_links, list_forms, click, fill, check, select,
    submit, back, forward, reload_page, history, get_cookies, set_cookie,
    clear_cookies, get_url, get_title, wait, find_text, wait_for_text,
    cache_stats, cache_clear, analyze_page, auto_login,
    auto_signup, save_credentials, get_credentials, list_credentials,
    delete_credentials, auto_login_vault, email_create, email_messages,
    email_read, email_code, fetch, download, save_page, extract,
    extract_json, new_tab, switch_tab, close_tab, list_tabs, record_start,
    record_stop, macro_run, macro_list, macro_rm, enable_js, disable_js,
    js_status, screenshot, set_proxy, status,
):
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
            "serverInfo": {"name": "ai-browser", "version": "0.3.0"},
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
