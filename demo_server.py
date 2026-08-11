"""Minimal demo web app: a login-protected site for testing ai-browser.

Zero dependencies, offline. Serves:
    GET  /            home page with links
    GET  /login       login form (username, password, remember)
    POST /login       sets a session cookie, redirects to /account
    GET  /account     protected page (works only with the cookie)
    GET  /logout      clears the cookie

Run:  python demo_server.py    (listens on 127.0.0.1:8080)
Then try the browser login flow against it:

    python cli.py http://127.0.0.1:8080/login
    or via the AI: navigate -> fill("1.1","admin") -> fill("1.2","secret") -> submit("1")
"""

from __future__ import annotations

import http.cookies
import http.server
import json
import sys
from urllib.parse import parse_qs

HOST, PORT = "127.0.0.1", 8080
USER, PASS = "admin", "secret"

PAGE = """<!doctype html>
<html><head><title>{title}</title></head><body>
<h1>{title}</h1>
{body}
</body></html>"""


def render(title: str, body: str) -> bytes:
    return PAGE.format(title=title, body=body).encode()


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep the console quiet
        pass

    def _redirect(self, *, location: str, cookie: str | None = None, status: int = 303) -> None:
        self.send_response(status)
        self.send_header("Location", location)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _cookie(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            return http.cookies.SimpleCookie(raw)["session"].value
        except KeyError:
            return None

    def do_GET(self) -> None:
        if self.path == "/login":
            body = render("Login", """
<form method="post" action="/login">
  <label>Username <input type="text" name="username" placeholder="alice"></label><br>
  <label>Password <input type="password" name="password" placeholder="••••"></label><br>
  <label><input type="checkbox" name="remember" value="yes"> remember me</label><br>
  <button type="submit" name="login" value="1">Log in</button>
</form>
<p><a href="/">back home</a></p>
""")
        elif self.path == "/account":
            if self._cookie() == "ok":
                body = render("Account", """
<p>You are logged in. This page is only visible with the session cookie.</p>
<ul>
  <li><a href="/settings">settings (also protected)</a></li>
  <li><a href="/logout">log out</a></li>
</ul>
<p><a href="/">home</a></p>
""")
            else:
                return self._redirect(location="/login")
        elif self.path == "/settings":
            body = render("Settings", """
<p>Settings page. %s</p>
<p><a href="/account">account</a></p>
""" % ("Protected too." if self._cookie() == "ok" else "Also protected."))
        elif self.path == "/logout":
            return self._redirect(location="/", cookie="session=; Max-Age=0")
        else:
            body = render("Home", """
<p>Welcome to the ai-browser demo site.</p>
<ul>
  <li><a href="/login">log in</a></li>
  <li><a href="/account">account</a></li>
  <li><a href="/about">about</a></li>
</ul>
""")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/login":
            return self._redirect(location="/login")
        length = int(self.headers.get("Content-Length", 0))
        data = parse_qs(self.rfile.read(length).decode())
        user = (data.get("username") or [""])[0]
        pwd = (data.get("password") or [""])[0]
        if user == USER and pwd == PASS:
            c = http.cookies.SimpleCookie()
            c["session"] = "ok"
            c["session"]["path"] = "/"
            c["session"]["max-age"] = 3600
            return self._redirect(location="/account", cookie=c.output(header=""))
        return self._redirect(location="/login?failed=1")


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"demo site on http://{HOST}:{PORT}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass