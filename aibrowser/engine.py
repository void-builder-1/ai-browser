"""Core browser engine: HTTP session, login/cookies, forms and links.

The engine is intentionally simple but real:
- keeps a persistent cookie jar on disk (so logins survive restarts)
- understands links, forms, inputs, selects, textareas
- renders pages to plain terminal text addressed by stable indices
- everything is reachable by index OR css selector, so the AI can drive
  it deterministically without a DOM.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

STATE_DIR = os.path.expanduser("~/.ai-browser")
COOKIES_FILE = os.path.join(STATE_DIR, "cookies.json")
HISTORY_FILE = os.path.join(STATE_DIR, "history.json")

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0 "
    "(ai-browser/0.1 terminal browser)"
)

_SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "title"}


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


@dataclass
class Form:
    index: int
    action: str
    method: str
    fields: list[Field] = field(default_factory=list)
    submit_buttons: list[str] = field(default_factory=list)


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _norm(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text) or ""


class Browser:
    """Stateful HTTP browser with a persistent session."""

    def __init__(self, state_dir: str = STATE_DIR, user_agent: str = USER_AGENT):
        self.state_dir = state_dir
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self.history: list[str] = []
        self.history_pos: int = -1
        self.current_url: str | None = None
        self.current_html: str = ""
        self.status_code: int | None = None
        self._links: list[Link] = []
        self._forms: list[Form] = []
        self._filled: dict[int, dict[int, str]] = {}
        self._load()

    # ------------------------------------------------------------- state
    def _load(self) -> None:
        try:
            with open(COOKIES_FILE, encoding="utf-8") as f:
                jar = requests.utils.cookiejar_from_dict(json.load(f))
            self.session.cookies = jar
        except Exception:
            pass
        try:
            with open(HISTORY_FILE, encoding="utf-8") as f:
                self.history = json.load(f)
            if self.history:
                self.history_pos = len(self.history) - 1
        except Exception:
            pass

    def _save(self) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        try:
            with open(COOKIES_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    requests.utils.dict_from_cookiejar(self.session.cookies),
                    f,
                    indent=2,
                )
        except Exception:
            pass
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(self.history, f, indent=2)

    def _push_history(self) -> None:
        if self.current_url and self.current_url != (self.history[self.history_pos] if self.history else None):
            self.history = self.history[: self.history_pos + 1]
            self.history.append(self.current_url)
            self.history_pos = len(self.history) - 1
            self._save()

    # ------------------------------------------------------- navigation
    def navigate(self, url: str, wait: float = 1.0, timeout: float = 30.0) -> str:
        """Open a URL. Returns a rendered text snapshot of the page."""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        resp = self.session.get(
            url,
            timeout=timeout,
            allow_redirects=True,
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        _, html = self._set_response(resp)
        if wait:
            time.sleep(wait)
        self._push_history()
        return self._page_snapshot(resp.status_code, note=f"Navigated to {resp.url}")

    def back(self) -> str:
        if self.history_pos <= 0:
            return "No page in history to go back to."
        self.history_pos -= 1
        return self._goto_index(self.history_pos)

    def forward(self) -> str:
        if self.history_pos >= len(self.history) - 1:
            return "No forward page."
        self.history_pos += 1
        return self._goto_index(self.history_pos)

    def reload(self) -> str:
        if not self.current_url:
            return "Nothing to reload."
        return self.navigate(self.current_url, wait=0)

    def _goto_index(self, idx: int) -> str:
        url = self.history[idx]
        resp = self.session.get(url, timeout=30, allow_redirects=True)
        _, html = self._set_response(resp)
        self._push_history()
        return self._page_snapshot(resp.status_code, note=f"Loaded from history: {resp.url}")

    def _set_response(self, resp: requests.Response) -> tuple[int, str]:
        self.status_code = resp.status_code
        self.current_url = resp.url
        self.current_html = resp.text
        self.__parse()
        return resp.status_code, resp.text

    # ---------------------------------------------------------- parsing
    def __parse(self) -> None:
        soup = BeautifulSoup(self.current_html, "html.parser")
        self._links, self._forms, self._filled = [], [], {}
        for a in soup.find_all("a"):
            href = a.get("href")
            if not href or href.startswith(("javascript:", "mailto:", "tel:")):
                continue
            text = _clean(a.get_text(" ", strip=True))
            self._links.append(Link(len(self._links) + 1, text or href, href))
        for form_tag in soup.find_all("form"):
            form = Form(
                index=len(self._forms) + 1,
                action=urljoin(self.current_url or "", form_tag.get("action", "")),
                method=(form_tag.get("method") or "get").lower(),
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
                f = Field(
                    index=len(form.fields) + 1,
                    tag=tag.name,
                    name=name,
                    id=tag.get("id"),
                    placeholder=tag.get("placeholder"),
                    type=ftype or tag.name,
                    value=tag.get("value"),
                    required=tag.has_attr("required"),
                    checked=tag.has_attr("checked"),
                )
                if tag.name == "select":
                    f.options = [
                        _clean(o.get_text(" ", strip=True))
                        for o in tag.find_all("option")
                        if o.get("value") is not None or o.get_text(strip=True)
                    ]
                form.fields.append(f)
            self._forms.append(form)

    # ------------------------------------------------------- interaction
    def click(self, target: str) -> str:
        """Click a link by index (e.g. '3') or text contained in its label."""
        link = self._find_link(target)
        if link is None:
            return "Link not found. Use list_links() and target by index."
        return self.navigate(urljoin(self.current_url or "", link.href), wait=1.0)

    def fill(self, target: str, value: str) -> str:
        """Fill a form field by 'form.field' index pair (e.g. '1.2') or by name/id."""
        field = self._find_field(target)
        if field is None:
            return "Field not found. Use list_forms() to see fields and their indices."
        self._filled.setdefault(self._field_form(field), {})[field.index] = value
        return f"Filled field {field.name or field.id or field.index} with {value!r}"

    def submit(self, form_target: str = "1") -> str:
        """Submit a form by index (default first). Returns the resulting page."""
        try:
            idx = int(form_target) if str(form_target).isdigit() else None
        except ValueError:
            idx = None
        form = next((f for f in self._forms if f.index == idx), None) if idx else (
            self._forms[0] if self._forms else None
        )
        if form is None:
            return "No form found on this page. Use list_forms() first."
        data: dict[str, str] = {}
        for f in form.fields:
            filled = self._filled.get(form.index, {}).get(f.index)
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
                resp = self.session.post(form.action or self.current_url, data=data, timeout=30, allow_redirects=True)
            else:
                resp = self.session.get(form.action or self.current_url, params=data, timeout=30, allow_redirects=True)
        except requests.RequestException as e:
            return f"Submit failed: {e}"
        _, _ = self._set_response(resp)
        self._push_history()
        self._save()
        return self._page_snapshot(resp.status_code, note=f"Submitted form {form.index} → {resp.url}")

    # ----------------------------------------------------------- lookup
    def _find_link(self, target: str) -> Link | None:
        if target.isdigit():
            return next((l for l in self._links if l.index == int(target)), None)
        t = target.lower()
        for l in self._links:
            if t in l.text.lower() or t in l.href.lower():
                return l
        return None

    def _field_form(self, f: Field) -> int:
        for form in self._forms:
            if f in form.fields:
                return form.index
        return 1

    def _find_field(self, target: str) -> Field | None:
        if "." in target and target.replace(".", "").isdigit():
            fi, ci = target.split(".")
            return next(
                (f for f in self._forms[int(fi) - 1].fields if f.index == int(ci)),
                None,
            ) if 1 <= int(fi) <= len(self._forms) else None
        for form in self._forms:
            for f in form.fields:
                if target in {f.name, f.id, f.placeholder} or (
                    f.id and target == f.id
                ) or (f.name and target == f.name):
                    return f
        return None

    # --------------------------------------------------------- rendering
    def _page_snapshot(self, status: int | None = None, note: str = "") -> str:
        """Render the current page as plain text the AI can act on."""
        soup = BeautifulSoup(self.current_html, "html.parser")
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        for t in soup(_SKIP_TAGS):
            t.decompose()
        out: list[str] = []
        if note:
            out.append(note)
        out.append(f"TITLE: {title}")
        out.append(f"URL: {self.current_url}  [status {status or self.status_code}]")
        seen: set[str] = set()
        snippets = []
        for tag in soup.find_all(["p", "h1", "h2", "h3", "li", "pre"]):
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
        if self._links:
            out.append("\nLINKS:")
            for l in self._links[:60]:
                out.append(f"  [{l.index}] {l.text[:80]} → {l.href[:120]}")
            if len(self._links) > 60:
                out.append(f"  ... {len(self._links) - 60} more links")
        for form in self._forms:
            out.append(f"\nFORM {form.index}: action={form.action} method={form.method.upper()}")
            for f in form.fields:
                desc = f"  [{form.index}.{f.index}] <{f.type or f.tag}>"
                if f.placeholder:
                    desc += f" placeholder={f.placeholder!r}"
                if f.name:
                    desc += f" name={f.name!r}"
                if f.id:
                    desc += f" id={f.id!r}"
                out.append(desc)
                if f.options:
                    out.append(f"    options: {', '.join(f.options[:8])}")
            if form.submit_buttons:
                out.append(f"  submit: {', '.join(form.submit_buttons)}")
        if not out:
            out.append("[empty page]")
        return "\n".join(out)[:12000]

    def read_page(self, raw: bool = False) -> str:
        if not self.current_html:
            return "No page loaded yet. Call navigate(url) first."
        if raw:
            return self.current_html[:12000]
        return self._page_snapshot()

    def list_links(self) -> str:
        if not self._links:
            return "No links on this page."
        return "\n".join(f"[{l.index}] {l.text[:80]} → {l.href[:120]}" for l in self._links)

    def list_forms(self) -> str:
        if not self._forms:
            return "No forms on this page."
        out = []
        for form in self._forms:
            out.append(f"FORM {form.index}: action={form.action} method={form.method.upper()}")
            for f in form.fields:
                out.append(
                    f"  [{form.index}.{f.index}] <{f.type or f.tag}> name={f.name!r} id={f.id!r} placeholder={f.placeholder!r} value={f.value!r}"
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
        self.session.cookies.set(name, value, domain=domain or None)
        self._save()
        return f"Cookie set: {name}={value}"

    def clear_cookies(self) -> str:
        self.session.cookies.clear()
        self._save()
        return "All cookies cleared."

    # ----------------------------------------------------------- misc
    def get_url(self) -> str:
        return self.current_url or "No page loaded."

    def get_title(self) -> str:
        if not self.current_html:
            return "No page loaded."
        soup = BeautifulSoup(self.current_html, "html.parser")
        return (soup.title.get_text(" ", strip=True) if soup.title else "") or self.current_url or ""

    def history_summary(self) -> str:
        if not self.history:
            return "History is empty."
        out = []
        for i, u in enumerate(self.history):
            marker = " →" if i == self.history_pos else "  "
            out.append(f"{marker} {i + 1}. {u}")
        return "\n".join(out)

    def wait(self, seconds: float) -> str:
        time.sleep(max(0.0, float(seconds)))
        return f"Waited {seconds}s."