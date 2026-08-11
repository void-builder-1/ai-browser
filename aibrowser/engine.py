"""Core browser engine: a real browser that lives in the terminal, no UI.

The engine is a full-featured terminal browser that an AI can control
completely — navigate, read, fill forms, log in, sign up, manage cookies,
handle 2FA, generate emails, store credentials, download files, and replay
whole processes. It works with plain HTML (fast, no dependencies) and
optionally upgrades to JavaScript rendering when Playwright is available.

Features:
- persistent cookie jar + encrypted credential vault on disk
- disposable email generation (mail.tm / 1secmail API)
- auto login / auto signup with smart field detection
- CAPTCHA + 2FA detection with instructions for the AI
- multiple tabs, each with own history, one shared session
- macros with conditions (if-page-contains, goto, etc.)
- proxy support (http/socks)
- everything addressable by index or CSS selector, so an AI can drive it
  like a human
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

STATE_DIR = os.path.expanduser("~/.ai-browser")
COOKIES_FILE = os.path.join(STATE_DIR, "cookies.json")
HISTORY_FILE = os.path.join(STATE_DIR, "history.json")
VAULT_FILE = os.path.join(STATE_DIR, "vault.json")
MACROS_DIR = os.path.join(STATE_DIR, "macros")
SCREENSHOTS_DIR = os.path.join(STATE_DIR, "screenshots")
DOWNLOADS_DIR = os.path.join(STATE_DIR, "downloads")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0 "
    "(ai-browser/0.3 terminal browser)"
)

_SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "title"}
_TEXT_TAGS = ["p", "h1", "h2", "h3", "h4", "li", "pre", "td", "th"]
_PASSWORD_NAMES = ("password", "pass", "pwd", "passwd", "pw")
_USERNAME_HINTS = ("user", "email", "login", "mail", "name", "account", "username")
_EMAIL_HINTS = ("email", "mail")
_NAME_HINTS = ("fullname", "full_name", "fname", "lname", "displayname", "realname", "name")
_CONFIRM_HINTS = ("confirm", "confirm_password", "confirmpassword", "password2", "retype", "repeat")
_PHONE_HINTS = ("phone", "mobile", "tel", "cell")
_CAPTCHA_HINTS = ("captcha", "recaptcha", "hcaptcha", "g-recaptcha", "turnstile")
_OTP_HINTS = ("otp", "code", "verification", "2fa", "two-factor", "authenticator", "mfa")
_CAPTCHA_MARKERS = (
    "g-recaptcha", "h-captcha", "cf-turnstile", "recaptcha", "captcha",
    "are you a robot", "verify you are human", "prove you are human",
)

# Optional JS engine (Playwright). Falls back to requests if unavailable.
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    _HAS_PLAYWRIGHT = True
except Exception:  # noqa: BLE001
    _HAS_PLAYWRIGHT = False


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _norm(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text) or ""


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.2f} MB"


def _has_playwright_browser() -> bool:
    if not _HAS_PLAYWRIGHT:
        return False
    return bool(shutil.which("chromium") or shutil.which("google-chrome")
                or shutil.which("firefox") or shutil.which("playwright"))


@dataclass
class Link:
    index: int
    text: str
    href: str


@dataclass
class Field:
    index: int
    tag: str
    name: str | None = None
    id: str | None = None
    placeholder: str | None = None
    type: str | None = None
    value: str | None = None
    options: list[str] = field(default_factory=list)
    required: bool = False
    checked: bool = False
    label: str | None = None
    autocomplete: str | None = None

    def is_email(self) -> bool:
        return (self.type == "email"
                or self.autocomplete == "email"
                or any(h in (self.name or "").lower() or h in (self.id or "").lower()
                       for h in _EMAIL_HINTS))

    def is_password(self) -> bool:
        return (self.type == "password"
                or self.autocomplete in ("current-password", "new-password")
                or any(h in (self.name or "").lower() or h in (self.id or "").lower()
                       for h in _PASSWORD_NAMES))

    def is_name(self) -> bool:
        if self.type in ("checkbox", "radio", "hidden", "submit"):
            return False
        return any(h in (self.name or "").lower() or h in (self.id or "").lower()
                   or h in (self.placeholder or "").lower()
                   for h in _NAME_HINTS)

    def is_username(self) -> bool:
        if self.type in ("checkbox", "radio", "hidden", "password", "submit"):
            return False
        return any(h in (self.name or "").lower() or h in (self.id or "").lower()
                   or h in (self.placeholder or "").lower()
                   for h in _USERNAME_HINTS)

    def is_confirm(self) -> bool:
        return self.is_password() and any(
            h in (self.name or "").lower() or h in (self.id or "").lower()
            or h in (self.placeholder or "").lower()
            for h in _CONFIRM_HINTS)

    def is_phone(self) -> bool:
        return self.type == "tel" or any(
            h in (self.name or "").lower() or h in (self.id or "").lower()
            for h in _PHONE_HINTS)

    def is_captcha(self) -> bool:
        return any(
            h in (self.name or "").lower() or h in (self.id or "").lower()
            or h in (self.placeholder or "").lower()
            for h in _CAPTCHA_HINTS)

    def is_otp(self) -> bool:
        return (self.autocomplete == "one-time-code"
                or any(h in (self.name or "").lower() or h in (self.id or "").lower()
                       for h in _OTP_HINTS))


@dataclass
class Form:
    index: int
    action: str
    method: str
    fields: list[Field] = field(default_factory=list)
    submit_buttons: list[str] = field(default_factory=list)
    name: str | None = None
    id: str | None = None

    def has_field(self, kind: str) -> bool:
        for f in self.fields:
            if kind == "email" and f.is_email():
                return True
            if kind == "password" and f.is_password():
                return True
            if kind == "phone" and f.is_phone():
                return True
        return False

    @property
    def has_captcha(self) -> bool:
        return any(f.is_captcha() for f in self.fields)


@dataclass
class TabState:
    url: str | None = None
    html: str = ""
    status_code: int | None = None
    history: list[str] = field(default_factory=list)
    history_pos: int = -1
    links: list[Link] = field(default_factory=list)
    forms: list[Form] = field(default_factory=list)
    filled: dict[int, dict[int, str]] = field(default_factory=dict)
    screenshot: str | None = None


def _obfuscate(password: str) -> str:
    """Obfuscate a secret with a device key so it's not plaintext on disk."""
    key = hashlib.sha256(platform.node().encode() + b"ai-browser").digest()
    iv = b"aibrowser-iv-00"
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # type: ignore
        encryptor = Cipher(algorithms.AES(key), modes.CFB(iv)).encryptor()
        return "aes:" + base64.b64encode(iv + encryptor.update(password.encode()) + encryptor.finalize()).decode()
    except Exception:  # noqa: BLE001 - cryptography not available, fallback
        return "obf:" + base64.b64encode(bytes(c ^ key[i % len(key)] for i, c in enumerate(password.encode()))).decode()


def _deobfuscate(token: str) -> str:
    if not token or ":" not in token:
        return token
    algo, data = token.split(":", 1)
    key = hashlib.sha256(platform.node().encode() + b"ai-browser").digest()
    try:
        if algo == "aes":
            from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # type: ignore
            raw = base64.b64decode(data)
            decryptor = Cipher(algorithms.AES(key), modes.CFB(raw[:16])).decryptor()
            return decryptor.update(raw[16:]) + decryptor.finalize()
        if algo == "obf":
            raw = base64.b64decode(data)
            return "".join(chr(c ^ key[i % len(key)]) for i, c in enumerate(raw))
    except Exception:  # noqa: BLE001
        return ""
    return token


class CredentialVault:
    """Stores site credentials (emails, usernames, passwords) per domain."""

    def __init__(self, path: str = VAULT_FILE):
        self.path = path
        self.data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except Exception:  # noqa: BLE001
            self.data = {}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:  # noqa: BLE001
            pass

    def save(self, domain: str, site: str, email: str = "", username: str = "",
             password: str = "", extra: dict | None = None) -> str:
        domain = domain.strip().lower() or "unknown"
        entry = self.data.setdefault(domain, {})
        updated = {
            "site": site,
            "email": email,
            "username": username,
            "password": _obfuscate(password) if password else "",
            "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if extra:
            updated.update(extra)
        entry.update(updated)
        self._save()
        return f"Saved credentials for {domain} (site={site})"

    def get(self, domain: str) -> dict | None:
        domain = domain.strip().lower()
        entry = self.data.get(domain)
        if not entry:
            return None
        out = dict(entry)
        if out.get("password"):
            out["password"] = _deobfuscate(out["password"])
        return out

    def all(self) -> str:
        if not self.data:
            return "Vault is empty."
        out = ["Credential vault:"]
        for domain, entry in sorted(self.data.items()):
            email = entry.get("email", "")
            user = entry.get("username", "")
            has_pass = bool(entry.get("password"))
            out.append(
                f"  {domain}: site={entry.get('site', '')} email={email} "
                f"username={user} password={'***' if has_pass else '(none)'}"
            )
        return "\n".join(out)

    def delete(self, domain: str) -> str:
        domain = domain.strip().lower()
        if domain not in self.data:
            return f"No credentials stored for {domain}."
        del self.data[domain]
        self._save()
        return f"Deleted credentials for {domain}."


# ---------------------------------------------------------------------------
# Disposable email (mail.tm + 1secmail fallback) so the AI can sign up for
# sites that need an email address without using a real one.
# ---------------------------------------------------------------------------
class DisposableEmail:
    def __init__(self, api: str = "mail.tm"):
        self.api = api
        self.address: str = ""
        self.token: str = ""
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def create(self, domain: str = "") -> str:
        """Create a fresh disposable inbox. Returns the address."""
        if self.api == "mail.tm":
            try:
                r = self.session.get("https://api.mail.tm/domains", timeout=15)
                r.raise_for_status()
                domains = [d["domain"] for d in r.json() if d.get("isActive")]
                dom = domain or (domains[0] if domains else "mail.tm")
                prefix = f"user{int(time.time()) % 1000000}"
                email = f"{prefix}@{dom}"
                r = self.session.post(
                    "https://api.mail.tm/accounts",
                    json={"address": email, "password": "aibrowser-pass-1"},
                    timeout=15,
                )
                r.raise_for_status()
                r = self.session.post(
                    "https://api.mail.tm/token",
                    json={"address": email, "password": "aibrowser-pass-1"},
                    timeout=15,
                )
                self.token = r.json().get("token", "")
                self.session.headers["Authorization"] = f"Bearer {self.token}"
                self.address = email
                return f"Created disposable inbox: {email}"
            except Exception as e:  # noqa: BLE001
                return f"mail.tm failed ({e}); try api=1secmail"
        return "Unknown email API. Use '1secmail' or 'mail.tm'."

    def messages(self) -> str:
        """List messages in the disposable inbox."""
        if not self.address:
            return "No inbox yet. create() one first."
        if self.api == "mail.tm":
            try:
                r = self.session.get("https://api.mail.tm/messages", timeout=15)
                r.raise_for_status()
                msgs = r.json()
                if not msgs:
                    return "Inbox empty."
                out = [f"Inbox ({self.address}):"]
                for m in msgs[:20]:
                    out.append(
                        f"  [{m.get('id')}] {m.get('from', {}).get('address', '?')} → "
                        f"{m.get('subject', '(no subject)')} at {m.get('createdAt', '')}"
                    )
                return "\n".join(out)
            except Exception as e:  # noqa: BLE001
                return f"Failed to read mail.tm inbox: {e}"
        return "Unsupported API."

    def read(self, message_id: str) -> str:
        """Read a message's full body."""
        if not self.address:
            return "No inbox yet."
        try:
            r = self.session.get(f"https://api.mail.tm/messages/{message_id}", timeout=15)
            r.raise_for_status()
            m = r.json()
            text = m.get("text") or ""
            html = m.get("html") or ""
            if html and not text:
                soup = BeautifulSoup(html, "html.parser")
                text = _clean(soup.get_text(" ", strip=True))
            return (
                f"From: {m.get('from', {}).get('address', '?')}\n"
                f"Subject: {m.get('subject', '')}\n"
                f"Date: {m.get('createdAt', '')}\n"
                f"---\n{text[:4000]}"
            )
        except Exception as e:  # noqa: BLE001
            return f"Failed to read message: {e}"

    def extract_code(self, message_id: str, regex: str = r"\b\d{4,8}\b") -> str:
        """Extract a verification code (OTP) from a message body."""
        body = self.read(message_id)
        match = re.search(regex, body)
        if match:
            return f"Found code: {match.group(0)}"
        return f"No code matched {regex!r} in message. Body:\n{body[:1500]}"

    def export(self) -> dict:
        return {"api": self.api, "address": self.address, "token": self.token}


# ---------------------------------------------------------------------------
class Browser:
    """Stateful terminal browser with tabs, persistent sessions and macros."""

    def __init__(self, state_dir: str = STATE_DIR, user_agent: str = USER_AGENT,
                 proxy: str = "", cache_size: int = 64):
        self.state_dir = state_dir
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self.session.headers.update({"Accept-Encoding": "gzip, deflate"})
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
            self.proxy = proxy
        else:
            self.proxy = ""
        # LRU page cache: url -> (html, status) so back/forward/reload are instant
        self._cache: dict[str, tuple[str, int]] = {}
        self._cache_size = cache_size
        self.tabs: list[TabState] = [TabState()]
        self.active: int = 0
        self._recording: str | None = None
        self._recorded: list[dict] = []
        self._playing: bool = False
        self.vault = CredentialVault(os.path.join(state_dir, "vault.json"))
        self.mail = DisposableEmail()
        self._pw: object | None = None  # playwright instance (lazy)
        self._browser: object | None = None
        self._js_enabled = False
        self._load()

    # ------------------------------------------------------------- cache
    def _cache_put(self, url: str, html: str, status: int) -> None:
        if len(self._cache) >= self._cache_size:
            try:
                self._cache.pop(next(iter(self._cache)))
            except StopIteration:
                pass
        self._cache[url] = (html, status)

    def _cache_get(self, url: str) -> tuple[str, int] | None:
        hit = self._cache.get(url)
        if hit:
            # refresh LRU order
            self._cache.pop(url)
            self._cache[url] = hit
        return hit

    def cache_clear(self) -> str:
        """Clear the in-memory page cache."""
        n = len(self._cache)
        self._cache.clear()
        return f"Page cache cleared ({n} entries)."

    # ------------------------------------------------------------- retry
    def _get(self, url: str, timeout: float, stream: bool = False,
             retries: int = 3, backoff: float = 0.5, **kw) -> requests.Response:
        last: Exception | None = None
        for attempt in range(retries):
            try:
                return self.session.get(url, timeout=timeout, stream=stream,
                                        allow_redirects=True, **kw)
            except requests.RequestException as e:
                last = e
                if attempt < retries - 1:
                    time.sleep(backoff * (attempt + 1))
        raise last  # type: ignore[misc]

    def _post(self, url: str, data: dict, timeout: float,
              retries: int = 3, backoff: float = 0.5) -> requests.Response:
        last: Exception | None = None
        for attempt in range(retries):
            try:
                return self.session.post(url, data=data, timeout=timeout,
                                         allow_redirects=True)
            except requests.RequestException as e:
                last = e
                if attempt < retries - 1:
                    time.sleep(backoff * (attempt + 1))
        raise last  # type: ignore[misc]

    # ------------------------------------------------------------- state
    @property
    def tab(self) -> TabState:
        return self.tabs[self.active]

    @property
    def current_url(self) -> str | None:
        return self.tab.url

    @property
    def current_html(self) -> str:
        return self.tab.html

    @property
    def status_code(self) -> int | None:
        return self.tab.status_code

    @property
    def history(self) -> list[str]:
        return self.tab.history

    @history.setter
    def history(self, value: list[str]) -> None:
        self.tab.history = value

    @property
    def history_pos(self) -> int:
        return self.tab.history_pos

    @history_pos.setter
    def history_pos(self, value: int) -> None:
        self.tab.history_pos = value

    @property
    def _links(self) -> list[Link]:
        return self.tab.links

    @_links.setter
    def _links(self, value: list[Link]) -> None:
        self.tab.links = value

    @property
    def _forms(self) -> list[Form]:
        return self.tab.forms

    @_forms.setter
    def _forms(self, value: list[Form]) -> None:
        self.tab.forms = value

    @property
    def _filled(self) -> dict:
        return self.tab.filled

    @_filled.setter
    def _filled(self, value: dict) -> None:
        self.tab.filled = value

    # ------------------------------------------------------- JS engine
    def enable_js(self, headless: bool = True) -> str:
        """Enable the JavaScript rendering engine (Playwright + Chromium).

        This upgrades the browser from HTML-only to a real Chromium browser
        running headless in the terminal. Requires: pip install playwright &&
        playwright install chromium (do this on a desktop or use termux-x11).
        """
        if not _HAS_PLAYWRIGHT:
            return ("Playwright is not installed. Run: pip install playwright "
                    "then: playwright install chromium")
        if _has_playwright_browser() and self._pw is None:
            try:
                self._pw = sync_playwright().start()
                self._browser = self._pw.chromium.launch(headless=headless)
                self._js_enabled = True
                return "JavaScript engine enabled (Chromium headless)."
            except Exception as e:  # noqa: BLE001
                return f"Failed to launch Chromium: {e}"
        return "JS engine status: " + ("enabled" if self._js_enabled else "not enabled yet")

    def disable_js(self) -> str:
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:  # noqa: BLE001
                pass
        self._browser = None
        self._js_enabled = False
        return "JavaScript engine disabled (back to HTML-only)."

    def js_status(self) -> str:
        status = "enabled" if self._js_enabled else "disabled"
        extra = ""
        if _HAS_PLAYWRIGHT and not self._js_enabled:
            extra = " (Playwright installed — run enable_js())"
        elif not _HAS_PLAYWRIGHT:
            extra = " (Playwright not installed)"
        return f"JavaScript engine: {status}{extra}"

    # ---------------------------------------------------------- state IO
    def _load(self) -> None:
        try:
            with open(os.path.join(self.state_dir, "cookies.json"), encoding="utf-8") as f:
                jar = requests.utils.cookiejar_from_dict(json.load(f))
            self.session.cookies = jar
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(os.path.join(self.state_dir, "history.json"), encoding="utf-8") as f:
                self.tab.history = json.load(f)
            if self.tab.history:
                self.tab.history_pos = len(self.tab.history) - 1
        except Exception:  # noqa: BLE001
            pass

    def _save(self) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        try:
            with open(os.path.join(self.state_dir, "cookies.json"), "w", encoding="utf-8") as f:
                json.dump(
                    requests.utils.dict_from_cookiejar(self.session.cookies),
                    f, indent=2,
                )
        except Exception:  # noqa: BLE001
            pass
        with open(os.path.join(self.state_dir, "history.json"), "w", encoding="utf-8") as f:
            json.dump(self.tab.history, f, indent=2)

    def _push_history(self) -> None:
        t = self.tab
        if t.url and t.url != (t.history[t.history_pos] if t.history else None):
            t.history = t.history[: t.history_pos + 1]
            t.history.append(t.url)
            t.history_pos = len(t.history) - 1
            self._save()

    # ------------------------------------------------------- navigation
    def navigate(self, url: str, wait: float = 0.3, timeout: float = 30.0) -> str:
        """Open a URL in the active tab. Returns a rendered text snapshot.

        Pages are cached in memory, so back/forward/reload are instant.
        Uses retry-with-backoff and gzip for speed and reliability.
        """
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if self._js_enabled:
            return self._navigate_js(url, wait, timeout)
        resp = self._get(
            url,
            timeout=timeout,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        _, _ = self._set_response(resp)
        if wait:
            time.sleep(wait)
        self._push_history()
        self._record("navigate", {"url": url, "wait": wait})
        return self._page_snapshot(resp.status_code, note=f"Navigated to {resp.url}")

    def _navigate_js(self, url: str, wait: float, timeout: float) -> str:
        page = self._browser.new_page()  # type: ignore
        page.set_default_timeout(int(timeout * 1000))
        try:
            page.goto(url, wait_until="domcontentloaded")
        except Exception as e:  # noqa: BLE001
            page.close()
            return f"JS navigation failed: {e}"
        if wait:
            page.wait_for_timeout(int(wait * 1000))
        html = page.content()
        page.close()
        self.tab.url = url
        self.tab.html = html
        self.tab.status_code = 200
        self.tab.links, self.tab.forms, self.tab.filled = [], [], {}
        self.__parse()
        self._push_history()
        self._record("navigate", {"url": url, "wait": wait})
        return self._page_snapshot(200, note=f"Navigated to {url} (JS engine)")

    def back(self) -> str:
        if self.tab.history_pos <= 0:
            return "No page in history to go back to."
        self.tab.history_pos -= 1
        out = self._goto_index(self.tab.history_pos)
        self._record("back")
        return out

    def forward(self) -> str:
        if self.tab.history_pos >= len(self.tab.history) - 1:
            return "No forward page."
        self.tab.history_pos += 1
        out = self._goto_index(self.tab.history_pos)
        self._record("forward")
        return out

    def reload(self) -> str:
        if not self.tab.url:
            return "Nothing to reload."
        out = self.navigate(self.tab.url, wait=0)
        self._record("reload_page")
        return out

    def _goto_index(self, idx: int) -> str:
        url = self.tab.history[idx]
        if self._js_enabled:
            return self._navigate_js(url, 0, 30)
        cached = self._cache_get(url)
        if cached:
            html, status = cached
            self.tab.url = url
            self.tab.html = html
            self.tab.status_code = status
            self.tab.links, self.tab.forms, self.tab.filled = [], [], {}
            self.__parse()
            note = f"Loaded from cache: {url}"
        else:
            resp = self._get(url, timeout=30)
            _, _ = self._set_response(resp)
            note = f"Loaded from history: {resp.url}"
        self._push_history()
        return self._page_snapshot(self.tab.status_code, note=note)

    def _set_response(self, resp: requests.Response) -> tuple[int, str]:
        self.tab.status_code = resp.status_code
        self.tab.url = resp.url
        self.tab.html = resp.text
        self.tab.links, self.tab.forms, self.tab.filled = [], [], {}
        self._cache_put(resp.url, resp.text, resp.status_code)
        self.__parse()
        return resp.status_code, resp.text

    # ---------------------------------------------------------- parsing
    def __parse(self) -> None:
        soup = BeautifulSoup(self.tab.html, "html.parser")
        for a in soup.find_all("a"):
            href = a.get("href")
            if not href or href.startswith(("javascript:", "mailto:", "tel:")):
                continue
            text = _clean(a.get_text(" ", strip=True))
            self.tab.links.append(Link(len(self.tab.links) + 1, text or href, href))
        for form_tag in soup.find_all("form"):
            form = Form(
                index=len(self.tab.forms) + 1,
                action=urljoin(self.tab.url or "", form_tag.get("action", "")),
                method=(form_tag.get("method") or "get").lower(),
                name=form_tag.get("name"),
                id=form_tag.get("id"),
            )
            for tag in form_tag.find_all(
                ["input", "select", "textarea", "button"], recursive=True
            ):
                name = tag.get("name")
                ftype = (tag.get("type") or "").lower()
                if tag.name == "button" or (tag.name == "input" and ftype == "submit"):
                    text = _clean(tag.get("value") or tag.get_text(" ", strip=True) or "submit")
                    form.submit_buttons.append(text or "submit")
                    continue
                if tag.name == "input" and ftype == "hidden":
                    continue
                # find the label associated with this field
                label = None
                fid = tag.get("id")
                if fid:
                    lbl = soup.find("label", attrs={"for": fid})
                    if lbl:
                        label = _clean(lbl.get_text(" ", strip=True))
                if not label:
                    parent = tag.find_parent("label")
                    if parent:
                        label = _clean(parent.get_text(" ", strip=True))
                f = Field(
                    index=len(form.fields) + 1,
                    tag=tag.name,
                    name=name,
                    id=fid,
                    placeholder=tag.get("placeholder"),
                    type=ftype or tag.name,
                    value=tag.get("value"),
                    required=tag.has_attr("required"),
                    checked=tag.has_attr("checked"),
                    label=label,
                    autocomplete=tag.get("autocomplete"),
                )
                if tag.name == "select":
                    f.options = [
                        _clean(o.get_text(" ", strip=True))
                        for o in tag.find_all("option")
                        if o.get("value") is not None or o.get_text(strip=True)
                    ]
                form.fields.append(f)
            self.tab.forms.append(form)

    # ------------------------------------------------------- interaction
    def click(self, target: str) -> str:
        """Click a link by index (e.g. '3') or text contained in its label."""
        link = self._find_link(target)
        if link is None:
            return "Link not found. Use list_links() and target by index."
        out = self.navigate(urljoin(self.tab.url or "", link.href), wait=1.0)
        self._record("click", {"target": target})
        return out

    def fill(self, target: str, value: str) -> str:
        """Fill a form field by 'form.field' index pair (e.g. '1.2') or by name/id."""
        field = self._find_field(target)
        if field is None:
            return "Field not found. Use list_forms() to see fields and their indices."
        self.tab.filled.setdefault(self._field_form(field), {})[field.index] = value
        self._record("fill", {"target": target, "value": value})
        return f"Filled field {field.name or field.id or field.index} with {value!r}"

    def check(self, target: str) -> str:
        """Check a checkbox or select a radio by 'form.field' index or name/id."""
        field = self._find_field(target)
        if field is None:
            return "Field not found."
        if field.type not in ("checkbox", "radio"):
            return f"Field {field.name or field.index} is not a checkbox/radio."
        self.tab.filled.setdefault(self._field_form(field), {})[field.index] = "on"
        self._record("check", {"target": target})
        return f"Checked {field.name or field.id or field.index}"

    def select(self, target: str, value: str) -> str:
        """Choose an option in a select dropdown by 'form.field' index or name/id."""
        field = self._find_field(target)
        if field is None:
            return "Field not found."
        if field.tag != "select":
            return f"Field {field.name or field.index} is not a select."
        if value not in field.options and not any(value.lower() == o.lower() for o in field.options):
            return f"Option {value!r} not available. Options: {', '.join(field.options[:10])}"
        self.tab.filled.setdefault(self._field_form(field), {})[field.index] = value
        self._record("select", {"target": target, "value": value})
        return f"Selected {value!r} for {field.name or field.index}"

    def submit(self, form_target: str = "1") -> str:
        """Submit a form by index (default first). Returns the resulting page."""
        form = self._find_form(form_target)
        if form is None:
            return "No form found on this page. Use list_forms() first."
        if form.has_captcha:
            return (
                "Form contains a CAPTCHA which requires human verification. "
                "Open the page in a real browser (save_page + view it) or use a CAPTCHA-solving service."
            )
        data: dict[str, str] = {}
        for f in form.fields:
            filled = self.tab.filled.get(form.index, {}).get(f.index)
            if f.tag == "select":
                chosen = filled or (f.options[0] if f.options else "")
                if f.name:
                    data[f.name] = chosen
            elif f.type in ("checkbox", "radio"):
                if filled is not None:
                    data[f.name] = filled if f.name else ""
            elif f.name:
                data[f.name] = filled if filled is not None else (f.value or "")
        try:
            if form.method == "post":
                resp = self._post(form.action or self.tab.url, data, timeout=30)
            else:
                resp = self._get(form.action or self.tab.url, timeout=30, params=data)
        except requests.RequestException as e:
            return f"Submit failed: {e}"
        _, _ = self._set_response(resp)
        self._push_history()
        self._save()
        self._record("submit", {"form": form_target})
        note = f"Submitted form {form.index} → {resp.url}"
        # auto-detect OTP / 2FA page after login
        if self._detect_otp():
            note += "\n[!] This page asks for a verification code (2FA/OTP)."
        if self._detect_captcha():
            note += "\n[!] This page contains a CAPTCHA."
        return self._page_snapshot(resp.status_code, note=note)

    # ------------------------------------------------- auto login / signup
    def auto_login(self, username: str, password: str) -> str:
        """Log in like a human would: find the login form and fill it.

        Picks the form that has a password field, fills the username with
        the first text/email field (matching placeholder/name when possible),
        fills the password, and submits. Returns the resulting page.
        """
        form = self._find_auth_form(need_email=False)
        if form is None:
            return "No login form found on this page (no password field)."
        user_field, pass_field = self._auth_fields(form)
        if user_field is None or pass_field is None:
            return "Login form found but no username/password fields."
        self.tab.filled.setdefault(form.index, {})[user_field.index] = username
        self.tab.filled.setdefault(form.index, {})[pass_field.index] = password
        self._record("auto_login", {"username": username, "password": password})
        return self.submit(str(form.index))

    def auto_signup(self, email: str, password: str, name: str = "") -> str:
        """Sign up like a human: find the signup form and fill it.

        Detects the email field (type=email or name/placeholder containing
        'mail'), fills name/password, repeats the password into a confirm
        field if the form has one, and submits. Returns the resulting page.
        """
        form = self._find_auth_form(need_email=True)
        if form is None:
            return "No signup form found on this page (no email field)."
        fills: dict[int, str] = {}
        email_field = pass_field = name_field = confirm_field = phone_field = None
        for f in form.fields:
            if f.is_email() and email_field is None:
                email_field = f
            elif f.is_confirm() and confirm_field is None:
                confirm_field = f
            elif f.is_password() and pass_field is None:
                pass_field = f
            elif f.is_phone() and phone_field is None:
                phone_field = f
            elif f.is_name() and name_field is None:
                name_field = f
        if email_field is None:
            return "Signup form found but no email field to fill."
        fills[email_field.index] = email
        if name_field is not None and name:
            fills[name_field.index] = name
        if pass_field is None:
            return "Signup form found but no password field."
        fills[pass_field.index] = password
        if confirm_field is not None:
            fills[confirm_field.index] = password
        self.tab.filled.setdefault(form.index, {}).update(fills)
        self._record("auto_signup", {"email": email, "password": password, "name": name})
        return self.submit(str(form.index))

    def _find_auth_form(self, need_email: bool = False) -> Form | None:
        for form in self.tab.forms:
            has_pass = any(f.is_password() for f in form.fields)
            has_text = any(
                not f.is_password() and f.tag == "input" and f.type in ("text", "email")
                for f in form.fields
            )
            if has_pass and has_text and (not need_email or form.has_field("email")):
                return form
        return None

    def _auth_fields(self, form: Form) -> tuple[Field | None, Field | None]:
        user_field = pass_field = None
        for f in form.fields:
            if f.is_password():
                if pass_field is None:
                    pass_field = f
            elif f.is_username() and user_field is None:
                user_field = f
            elif f.tag == "input" and f.type in ("text", "email") and user_field is None:
                user_field = f
        return user_field, pass_field

    # ------------------------------------------------ detection helpers
    def _detect_otp(self) -> bool:
        if not self.tab.html:
            return False
        soup = BeautifulSoup(self.tab.html, "html.parser")
        for inp in soup.find_all("input"):
            ac = (inp.get("autocomplete") or "").lower()
            name = (inp.get("name") or "").lower()
            if ac == "one-time-code" or any(h in name for h in _OTP_HINTS):
                return True
        text = _clean(soup.get_text(" ", strip=True)).lower()
        for kw in ("verification code", "enter the code", "two-factor", "one-time password",
                   "enter your otp", "authenticator code", "check your email for a code"):
            if kw in text:
                return True
        return False

    def _detect_captcha(self) -> bool:
        if not self.tab.html:
            return False
        soup = BeautifulSoup(self.tab.html, "html.parser")
        if soup.find(class_=re.compile("g-recaptcha|h-captcha|cf-turnstile|recaptcha", re.I)):
            return True
        for iframe in soup.find_all("iframe"):
            src = iframe.get("src") or ""
            if "captcha" in src.lower():
                return True
        text = _clean(soup.get_text(" ", strip=True)).lower()
        return any(m in text for m in _CAPTCHA_MARKERS[4:])

    def analyze_page(self) -> str:
        """Analyze the current page: login/signup/2FA/captcha detection + hints."""
        if not self.tab.html:
            return "No page loaded."
        out = [f"Page analysis for {self.tab.url}:"]
        if self._detect_captcha():
            out.append("  ⚠ CAPTCHA detected (recaptcha/hcaptcha/turnstile).")
        if self._detect_otp():
            out.append("  ⚠ 2FA/OTP detected — a verification code is required.")
        if self.tab.forms:
            auth = self._find_auth_form(need_email=False)
            signup = self._find_auth_form(need_email=True)
            if signup:
                out.append("  ✅ Signup form detected (email field present).")
            elif auth:
                out.append("  ✅ Login form detected.")
            else:
                out.append("  ℹ Forms present but not auth-related.")
            for f in self.tab.forms:
                required = [x.name or f"field{x.index}" for x in f.fields if x.required]
                if required:
                    out.append(f"  FORM {f.index} required fields: {', '.join(required)}")
        else:
            out.append("  No forms on this page.")
        out.append("  Hint: use auto_login(username, password) or auto_signup(email, password, name).")
        return "\n".join(out)

    # ------------------------------------------------- data fetching
    def fetch(self, url: str, wait: float = 0.0, timeout: float = 30.0) -> str:
        """Fetch a URL and show its raw content (HTML, JSON, CSV, text...).

        Like navigate, but returns the response body itself (cropped to
        50 KB) with status and content-type, so the AI can read API data.
        """
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        resp = self._get(url, timeout=timeout)
        _, _ = self._set_response(resp)
        if wait:
            time.sleep(wait)
        self._push_history()
        ctype = resp.headers.get("Content-Type", "?") or "?"
        body = resp.text
        out = [
            f"FETCH: {resp.url}",
            f"Status: {resp.status_code}  Content-Type: {ctype}  Size: {_human_size(len(body.encode()))}",
            "-" * 60,
        ]
        out.append(body[:50000])
        if len(body) > 50000:
            out.append(f"\n[truncated; {len(body)} chars total]")
        self._record("fetch", {"url": url, "wait": wait})
        return "\n".join(out)[:54000]

    def download(self, url: str, filename: str = "") -> str:
        """Download a URL's raw bytes to a file (binary safe).

        Filename defaults to ~/.ai-browser/downloads/<basename>.
        """
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        if not filename:
            name = os.path.basename(urlparse(url).path) or "download.bin"
            os.makedirs(DOWNLOADS_DIR, exist_ok=True)
            filename = os.path.join(DOWNLOADS_DIR, name)
        resp = self._get(url, timeout=120, stream=True)
        resp.raise_for_status()
        os.makedirs(os.path.dirname(os.path.abspath(filename)) or ".", exist_ok=True)
        with open(filename, "wb") as f:
            for chunk in resp.iter_content(64 * 1024):
                f.write(chunk)
        self._record("download", {"url": url, "filename": filename})
        return f"Saved {resp.url} → {filename} ({_human_size(os.path.getsize(filename))})"

    def save_page(self, filename: str = "aibrowser_latest.html") -> str:
        """Save the current page's HTML to a file."""
        if not self.tab.html:
            return "No page loaded yet."
        os.makedirs(os.path.dirname(os.path.abspath(filename)) or ".", exist_ok=True)
        with open(filename, "w", encoding="utf-8") as f:
            f.write(self.tab.html)
        self._record("save_page", {"filename": filename})
        return f"Saved current page → {filename} ({_human_size(len(self.tab.html.encode()))})"

    def extract(self, selector: str) -> str:
        """Extract data from the current page with a CSS selector.

        Returns one line per matched element (text content, cropped).
        Example: extract('table tr') → rows of the first table.
        """
        if not self.tab.html:
            return "No page loaded yet."
        soup = BeautifulSoup(self.tab.html, "html.parser")
        matches = soup.select(selector)
        if not matches:
            return f"No elements matched {selector!r}."
        out = [f"Extracted {len(matches)} elements with {selector!r}:"]
        for el in matches[:200]:
            text = _clean(el.get_text(" ", strip=True))[:200]
            out.append(f"  - {text or el.name}")
        self._record("extract", {"selector": selector})
        return "\n".join(out)

    def extract_json(self, selector: str, attr: str = "data") -> str:
        """Extract structured data from a page as JSON (attributes of matched elements)."""
        if not self.tab.html:
            return "No page loaded yet."
        soup = BeautifulSoup(self.tab.html, "html.parser")
        matches = soup.select(selector)
        if not matches:
            return f"No elements matched {selector!r}."
        data = []
        for el in matches[:200]:
            item = {"tag": el.name, "text": _clean(el.get_text(" ", strip=True))[:200]}
            if el.has_attr(attr):
                item[attr] = el.get(attr)
            data.append(item)
        return json.dumps(data, indent=2, ensure_ascii=False)[:20000]

    # ------------------------------------------------------------ tabs
    def new_tab(self, url: str = "") -> str:
        """Open a new tab (numbered). Shares cookies/login with other tabs."""
        self.tabs.append(TabState())
        self.active = len(self.tabs) - 1
        label = f"Tab {self.active + 1} opened"
        if url:
            label += f" → {url}"
            label += f"\n{self.navigate(url)}"
        return label

    def switch_tab(self, n: str) -> str:
        """Switch to tab by number (1-based). Returns its current page."""
        try:
            idx = int(n) - 1
        except ValueError:
            return "Usage: switch_tab(<number>)"
        if not 0 <= idx < len(self.tabs):
            return f"No tab {n}. Tabs: {len(self.tabs)}"
        self.active = idx
        if self.tab.html:
            return self._page_snapshot(note=f"Switched to tab {idx + 1}")
        return f"Switched to tab {idx + 1}: Blank page (navigate to it)."

    def close_tab(self, n: str = "") -> str:
        """Close a tab by number (default: active). Last tab cannot be closed."""
        idx = self.active
        if n:
            try:
                idx = int(n) - 1
            except ValueError:
                return "Usage: close_tab(<number | blank for active>)"
        if len(self.tabs) <= 1:
            return "Cannot close the last tab."
        if not 0 <= idx < len(self.tabs):
            return f"No tab {n}."
        self.tabs.pop(idx)
        self.active = min(self.active, len(self.tabs) - 1)
        return f"Closed tab {idx + 1}. Now on tab {self.active + 1}:\n{self._page_snapshot() if self.tab.html else 'Blank page.'}"

    def list_tabs(self) -> str:
        """List all open tabs, marking the active one with ▶."""
        if not self.tabs:
            return "No tabs."
        out = []
        for i, t in enumerate(self.tabs):
            marker = "▶" if i == self.active else " "
            title = ""
            if t.html:
                soup = BeautifulSoup(t.html, "html.parser")
                title = (soup.title.get_text(" ", strip=True) if soup.title else "") or ""
            label = f" {title}" if title else ""
            out.append(f"{marker} [{i + 1}] {t.url or 'blank'}{label}")
        return "\n".join(out)

    # ---------------------------------------------------------- macros
    def record_start(self, name: str) -> str:
        """Start recording a macro (a reusable process the AI or human does
        once, then replays anywhere): navigate, click, fill, submit, fetch,
        save, wait... every action is captured."""
        name = re.sub(r"[^\w\-]", "_", name.strip()) or f"macro_{int(time.time())}"
        self._recording = name
        self._recorded = []
        return f"Recording started → '{name}'. Do things (navigate, login, signup, fetch...), then record_stop()."

    def record_stop(self) -> str:
        """Stop recording and save the macro."""
        if self._recording is None:
            return "Not recording."
        name = self._recording
        os.makedirs(MACROS_DIR, exist_ok=True)
        path = os.path.join(MACROS_DIR, f"{name}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"name": name, "steps": self._recorded}, f, indent=2)
        self._recording = None
        steps = len(self._recorded)
        self._recorded = []
        return f"Macro '{name}' saved with {steps} steps → {path}"

    def _record(self, tool: str, args: dict | None = None) -> None:
        if self._recording is None or self._playing:
            return
        self._recorded.append({"tool": tool, "args": args or {}})

    def macro_run(self, name: str) -> str:
        """Replay a recorded macro (a whole human process) from start to end.

        Supports conditionals: a step with 'if_contains' only runs when the
        current page contains that text; 'else' runs otherwise; 'goto <n>'
        jumps to step n; 'stop' halts the macro.
        """
        path = os.path.join(MACROS_DIR, f"{name}.json")
        if not os.path.exists(path):
            return f"No macro '{name}'. Macros: {self.macro_list()}"
        with open(path, encoding="utf-8") as f:
            macro = json.load(f)
        steps = macro.get("steps", [])
        if not steps:
            return f"Macro '{name}' is empty."
        self._playing = True
        out = [f"▶ Running macro '{name}' ({len(steps)} steps)"]
        dispatch = {
            "navigate": lambda a: self.navigate(**a),
            "click": lambda a: self.click(a["target"]),
            "fill": lambda a: self.fill(a["target"], a["value"]),
            "check": lambda a: self.check(a["target"]),
            "select": lambda a: self.select(a["target"], a["value"]),
            "submit": lambda a: self.submit(a.get("form", "1")),
            "back": lambda a: self.back(),
            "forward": lambda a: self.forward(),
            "reload_page": lambda a: self.reload(),
            "wait": lambda a: self.wait(a["seconds"]),
            "fetch": lambda a: self.fetch(**a),
            "download": lambda a: self.download(a["url"], a.get("filename", "")),
            "save_page": lambda a: self.save_page(a["filename"]),
            "extract": lambda a: self.extract(a["selector"]),
            "auto_login": lambda a: self.auto_login(a["username"], a["password"]),
            "auto_signup": lambda a: self.auto_signup(a["email"], a["password"], a.get("name", "")),
            "vault_save": lambda a: self.vault.save(**a),
            "email_create": lambda a: self.mail.create(a.get("domain", "")),
            "email_messages": lambda a: self.mail.messages(),
            "email_read": lambda a: self.mail.read(a["message_id"]),
        }
        try:
            i = 0
            while i < len(steps):
                step = steps[i]
                i += 1
                tool = step.get("tool")
                args = step.get("args") or {}
                # conditional execution
                if "if_contains" in args:
                    cond = args.pop("if_contains")
                    page_text = self.read_page(raw=True).lower() if self.tab.html else ""
                    if cond.lower() not in page_text:
                        continue  # skip this step (and its paired 'else')
                if tool == "goto":
                    try:
                        i = max(0, int(args.get("step", 1)) - 1)
                    except (TypeError, ValueError):
                        out.append("  [!] goto needs a step number")
                    continue
                if tool == "stop":
                    out.append("  [stop] macro halted.")
                    break
                fn = dispatch.get(tool)
                if fn is None:
                    out.append(f"  [{i}] SKIP unknown step '{tool}'")
                    continue
                result = fn(args)
                first = (result or "").splitlines()
                preview = first[0][:120] if first else ""
                out.append(f"  [{i}] {tool} → {preview or result[:120]}")
        except Exception as e:  # noqa: BLE001
            out.append(f"  [!] macro failed at step {i}: {e}")
        finally:
            self._playing = False
        out.append(f"✔ Macro '{name}' finished.")
        return "\n".join(out)

    def macro_list(self) -> str:
        """List all saved macros (recorded processes)."""
        if not os.path.isdir(MACROS_DIR):
            return "No macros yet. Record one with record_start(<name>)."
        names = sorted(f[:-5] for f in os.listdir(MACROS_DIR) if f.endswith(".json"))
        if not names:
            return "No macros yet. Record one with record_start(<name>)."
        out = []
        for n in names:
            try:
                with open(os.path.join(MACROS_DIR, f"{n}.json"), encoding="utf-8") as f:
                    steps = len(json.load(f).get("steps", []))
            except Exception:  # noqa: BLE001
                steps = 0
            out.append(f"  {n} ({steps} steps)")
        return "Macros:\n" + "\n".join(out)

    def macro_rm(self, name: str) -> str:
        """Delete a saved macro."""
        path = os.path.join(MACROS_DIR, f"{name}.json")
        if not os.path.exists(path):
            return f"No macro '{name}'."
        os.remove(path)
        return f"Deleted macro '{name}'."

    # ------------------------------------------------------- screenshots
    def screenshot(self, filename: str = "") -> str:
        """Take a screenshot of the current page (only in JS mode)."""
        if not self._js_enabled:
            return "Screenshots require the JS engine. Run enable_js() first."
        os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
        if not filename:
            filename = os.path.join(SCREENSHOTS_DIR, f"shot_{int(time.time())}.png")
        page = self._browser.new_page()  # type: ignore
        try:
            page.goto(self.tab.url or "", wait_until="domcontentloaded")
            page.screenshot(path=filename)
            return f"Screenshot saved → {filename}"
        except Exception as e:  # noqa: BLE001
            return f"Screenshot failed: {e}"
        finally:
            page.close()

    # ----------------------------------------------------------- lookup
    def _find_form(self, target: str) -> Form | None:
        try:
            idx = int(target) if str(target).isdigit() else None
        except ValueError:
            idx = None
        if idx is not None:
            return next((f for f in self.tab.forms if f.index == idx), None)
        return self.tab.forms[0] if self.tab.forms else None

    def _find_link(self, target: str) -> Link | None:
        if target.isdigit():
            return next((l for l in self.tab.links if l.index == int(target)), None)
        t = target.lower()
        for l in self.tab.links:
            if t in l.text.lower() or t in l.href.lower():
                return l
        return None

    def _field_form(self, f: Field) -> int:
        for form in self.tab.forms:
            if f in form.fields:
                return form.index
        return 1

    def _find_field(self, target: str) -> Field | None:
        if "." in target and target.replace(".", "").isdigit():
            fi, ci = target.split(".")
            return next(
                (f for f in self.tab.forms[int(fi) - 1].fields if f.index == int(ci)),
                None,
            ) if 1 <= int(fi) <= len(self.tab.forms) else None
        for form in self.tab.forms:
            for f in form.fields:
                if target in {f.name, f.id, f.placeholder} or (
                    f.id and target == f.id
                ) or (f.name and target == f.name):
                    return f
        return None

    # --------------------------------------------------------- rendering
    def _page_snapshot(self, status: int | None = None, note: str = "") -> str:
        """Render the current page as plain text the AI can act on."""
        soup = BeautifulSoup(self.tab.html, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        for t in soup(_SKIP_TAGS):
            t.decompose()
        out: list[str] = []
        if note:
            out.append(note)
        out.append(f"TITLE: {title}")
        out.append(f"URL: {self.tab.url}  [status {status or self.tab.status_code}]")
        if self._detect_captcha():
            out.append("⚠ CAPTCHA DETECTED on this page")
        if self._detect_otp():
            out.append("⚠ 2FA/OTP DETECTED — verification code required")
        seen: set[str] = set()
        snippets = []
        for tag in soup.find_all(_TEXT_TAGS):
            text = _clean(tag.get_text(" ", strip=True))
            if text and text not in seen:
                seen.add(text)
                snippets.append(text)
        too_long = False
        for s in snippets[:60]:
            if len(s) > 300:
                s = s[:300] + "…"
                too_long = True
            out.append(s)
        if too_long:
            out.append("[text truncated; page much longer]")
        if self.tab.links:
            out.append("\nLINKS:")
            for l in self.tab.links[:60]:
                out.append(f"  [{l.index}] {l.text[:80]} → {l.href[:120]}")
            if len(self.tab.links) > 60:
                out.append(f"  ... {len(self.tab.links) - 60} more links")
        for form in self.tab.forms:
            out.append(f"\nFORM {form.index}: action={form.action} method={form.method.upper()}")
            for f in form.fields:
                desc = f"  [{form.index}.{f.index}] <{f.type or f.tag}>"
                if f.placeholder:
                    desc += f" placeholder={f.placeholder!r}"
                if f.name:
                    desc += f" name={f.name!r}"
                if f.id:
                    desc += f" id={f.id!r}"
                if f.required:
                    desc += " [required]"
                if f.label:
                    desc += f" label={f.label!r}"
                out.append(desc)
                if f.options:
                    out.append(f"    options: {', '.join(f.options[:8])}")
            if form.submit_buttons:
                out.append(f"  submit: {', '.join(form.submit_buttons)}")
        if not out:
            out.append("[empty page]")
        return "\n".join(out)[:12000]

    def read_page(self, raw: bool = False) -> str:
        if not self.tab.html:
            return "No page loaded yet. Call navigate(url) first."
        if raw:
            return self.tab.html[:12000]
        return self._page_snapshot()

    def list_links(self) -> str:
        if not self.tab.links:
            return "No links on this page."
        return "\n".join(f"[{l.index}] {l.text[:80]} → {l.href[:120]}" for l in self.tab.links)

    def list_forms(self) -> str:
        if not self.tab.forms:
            return "No forms on this page."
        out = []
        for form in self.tab.forms:
            out.append(f"FORM {form.index}: action={form.action} method={form.method.upper()}")
            for f in form.fields:
                out.append(
                    f"  [{form.index}.{f.index}] <{f.type or f.tag}> name={f.name!r} id={f.id!r} placeholder={f.placeholder!r} value={f.value!r} required={f.required}"
                )
            out.append(f"  submit buttons: {', '.join(form.submit_buttons) or 'none'}")
        return "\n".join(out)

    # ------------------------------------------------------------ cookies
    def get_cookies(self) -> str:
        d = requests.utils.dict_from_cookiejar(self.session.cookies)
        if not d:
            return "No cookies (not logged in yet, or site uses none)."
        return "\n".join(f"{k} = {v}" for k, v in d.items())

    def set_cookie(self, name: str, value: str, domain: str = "") -> str:
        if domain:
            self.session.cookies.set(name, value, domain=domain)
        else:
            self.session.cookies.set(name, value)
        self._save()
        return f"Cookie set: {name}={value}"

    def clear_cookies(self) -> str:
        self.session.cookies.clear()
        self._save()
        return "All cookies cleared."

    # -------------------------------------------------- credentials
    def save_credentials(self, site: str, email: str = "", username: str = "",
                         password: str = "", **extra) -> str:
        """Store credentials for a site in the local vault (obfuscated on disk)."""
        domain = urlparse(site).netloc or site
        return self.vault.save(domain, site, email, username, password, extra or None)

    def get_credentials(self, domain: str) -> str:
        """Retrieve stored credentials for a domain (password decrypted)."""
        entry = self.vault.get(domain)
        if not entry:
            return f"No credentials stored for '{domain}'. Use save_credentials() to store them."
        return (f"Credentials for {domain}:\n"
                f"  site: {entry.get('site', '')}\n"
                f"  email: {entry.get('email', '')}\n"
                f"  username: {entry.get('username', '')}\n"
                f"  password: {entry.get('password', '')}")

    def list_credentials(self) -> str:
        """List all stored credentials (passwords hidden)."""
        return self.vault.all()

    def delete_credentials(self, domain: str) -> str:
        return self.vault.delete(domain)

    def auto_login_vault(self, domain: str) -> str:
        """Log in automatically using credentials stored in the vault."""
        entry = self.vault.get(domain)
        if not entry:
            return f"No stored credentials for '{domain}'. Save them with save_credentials()."
        user = entry.get("email") or entry.get("username") or ""
        password = entry.get("password") or ""
        if not user or not password:
            return f"Stored credentials for '{domain}' are incomplete."
        return self.auto_login(user, password)

    # ------------------------------------------------------- email tools
    def email_create(self, domain: str = "") -> str:
        """Create a disposable email inbox (for signups that need an email)."""
        return self.mail.create(domain)

    def email_messages(self) -> str:
        """List messages in the disposable inbox (e.g. verification emails)."""
        return self.mail.messages()

    def email_read(self, message_id: str) -> str:
        """Read the full body of a message from the disposable inbox."""
        return self.mail.read(message_id)

    def email_code(self, message_id: str, regex: str = r"\b\d{4,8}\b") -> str:
        """Extract a verification code (OTP) from an email."""
        return self.mail.extract_code(message_id, regex)

    # ----------------------------------------------------------- misc
    def get_url(self) -> str:
        return self.tab.url or "No page loaded."

    def get_title(self) -> str:
        if not self.tab.html:
            return "No page loaded."
        soup = BeautifulSoup(self.tab.html, "html.parser")
        return (soup.title.get_text(" ", strip=True) if soup.title else "") or self.tab.url or ""

    def history_summary(self) -> str:
        if not self.tab.history:
            return "History is empty."
        out = []
        for i, u in enumerate(self.tab.history):
            marker = " →" if i == self.tab.history_pos else "  "
            out.append(f"{marker} {i + 1}. {u}")
        return "\n".join(out)

    def wait(self, seconds: float) -> str:
        time.sleep(max(0.0, float(seconds)))
        return f"Waited {seconds}s."

    def find_text(self, query: str, limit: int = 10) -> str:
        """Search the current page's visible text for a phrase. Returns matches."""
        if not self.tab.html:
            return "No page loaded."
        soup = BeautifulSoup(self.tab.html, "html.parser")
        for t in soup(_SKIP_TAGS):
            t.decompose()
        text = _clean(soup.get_text(" ", strip=True))
        needle = query.lower()
        hits = []
        start = 0
        while len(hits) < limit:
            idx = text.lower().find(needle, start)
            if idx == -1:
                break
            lo, hi = max(0, idx - 60), min(len(text), idx + len(query) + 60)
            snippet = text[lo:hi]
            hits.append(f"  ...{snippet}...")
            start = idx + len(query)
        if not hits:
            return f"'{query}' not found on this page."
        return f"Found {len(hits)} occurrence(s) of '{query}':\n" + "\n".join(hits)

    def wait_for_text(self, text: str, timeout: float = 15.0, interval: float = 0.5) -> str:
        """Reload the page until the given text appears (up to timeout)."""
        deadline = time.time() + max(1.0, float(timeout))
        while time.time() < deadline:
            self.reload()
            page = self.read_page(raw=True).lower()
            if text.lower() in page:
                return f"Found '{text}' after reload — page updated."
            time.sleep(interval)
        return f"Timed out waiting for '{text}' after {timeout}s."

    def cache_stats(self) -> str:
        """Show page cache usage."""
        return f"Page cache: {len(self._cache)}/{self._cache_size} entries."

    def set_proxy(self, proxy: str) -> str:
        """Set an HTTP/SOCKS proxy for all requests (e.g. socks5://127.0.0.1:9050)."""
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
            self.proxy = proxy
            return f"Proxy set: {proxy}"
        self.session.proxies.clear()
        self.proxy = ""
        return "Proxy cleared."

    def status(self) -> str:
        """Overall browser status: JS engine, proxy, tabs, vault count, email."""
        return (
            f"ai-browser status:\n"
            f"  JS engine: {'enabled' if self._js_enabled else 'disabled'}"
            + (" (Playwright)" if _HAS_PLAYWRIGHT else " (not installed)")
            + "\n"
            f"  Proxy: {self.proxy or 'none'}\n"
            f"  Tabs: {len(self.tabs)} (active: {self.active + 1})\n"
            f"  Current: {self.tab.url or 'blank'}\n"
            f"  Vault entries: {len(self.vault.data)}\n"
            f"  Disposable inbox: {self.mail.address or 'not created'}"
        )
