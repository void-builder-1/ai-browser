"""Demo web app: a site with signup (email), login, account data and APIs.

Zero dependencies, offline. Serves:
    GET  /              home page
    GET  /signup        signup form: name, email, password, confirm
    POST /signup        creates the account, logs you in, redirects /account
    GET  /login         login form (username OR email, password)
    POST /login         sets a session cookie, redirects /account
    GET  /account       protected: your profile (email, name, joined)
    GET  /users         table of all users (fetchable data)
    GET  /api/users     JSON list of all users
    GET  /api/me        JSON of the logged-in account (needs cookie)
    GET  /logout        clears the cookie

Run:  python demo_server.py    (listens on 127.0.0.1:8080)
Then let the AI drive the whole flow through the MCP server:
    navigate(/signup) -> auto_signup(email, pass, name) -> fetch(/api/me)
    -> logout -> auto_login -> fetch(/api/users) -> new_tab -> ...
"""

from __future__ import annotations

import http.cookies
import http.server
import json
import sys
import time
from urllib.parse import parse_qs

HOST, PORT = "127.0.0.1", 8080

USERS: dict[str, dict] = {}  # email -> {name, password, joined}
ADMIN = {"emma@example.com": {"name": "Emma Admin", "email": "emma@example.com", "password": "secret", "joined": "2026-01-01"}}
ADMIN["admin@example.com"] = {"name": "Admin", "email": "admin@example.com", "password": "secret", "joined": "2026-01-01"}
USERS.update(ADMIN)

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

    def _set_session(self, email: str) -> str:
        c = http.cookies.SimpleCookie()
        c["session"] = email
        c["session"]["path"] = "/"
        c["session"]["max-age"] = 3600
        return c.output(header="")

    def _cookie(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            return http.cookies.SimpleCookie(raw)["session"].value
        except KeyError:
            return None

    def _current_user(self) -> dict | None:
        email = self._cookie()
        if email and email in USERS:
            return USERS[email]
        return None

    def _send_json(self, obj: dict | list) -> None:
        body = json.dumps(obj, indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        user = self._current_user()

        if self.path == "/signup":
            body = render("Sign up", """
<form method="post" action="/signup">
  <label>Name <input type="text" name="name" placeholder="Alice Doe" required></label><br>
  <label>Email <input type="email" name="email" placeholder="alice@example.com" required></label><br>
  <label>Password <input type="password" name="password" placeholder="••••••" required></label><br>
  <label>Confirm <input type="password" name="confirm" placeholder="••••••" required></label><br>
  <button type="submit" name="signup" value="1">Create account</button>
</form>
<p>Already have an account? <a href="/login">log in</a></p>
""")
        elif self.path == "/login":
            body = render("Login", """
<form method="post" action="/login">
  <label>Email or username <input type="text" name="username" placeholder="alice@example.com"></label><br>
  <label>Password <input type="password" name="password" placeholder="••••••"></label><br>
  <button type="submit" name="login" value="1">Log in</button>
</form>
<p>New here? <a href="/signup">sign up</a></p>
""")
        elif self.path == "/account":
            if user is None:
                return self._redirect(location="/login")
            body = render("Account", f"""
<p>Logged in securely. Your data:</p>
<table border="1">
  <tr><th>Email</th><th>Name</th><th>Joined</th></tr>
  <tr><td>{user['email']}</td><td>{user['name']}</td><td>{user['joined']}</td></tr>
</table>
<p><a href="/users">all users (data)</a> ·
   <a href="/api/me">my JSON</a> ·
   <a href="/api/users">users JSON</a></p>
<p><a href="/logout">log out</a></p>
""")
        elif self.path == "/users":
            rows = "".join(
                f"<tr><td>{e}</td><td>{u['name']}</td><td>{u['joined']}</td></tr>"
                for e, u in USERS.items()
            )
            body = render("Users", f"""
<p>All accounts on this site:</p>
<table border="1">
  <tr><th>Email</th><th>Name</th><th>Joined</th></tr>
  {rows}
</table>
<p><a href="/api/users">fetch as JSON</a> · <a href="/">home</a></p>
""")
        elif self.path == "/static/test.txt":
            body = b"hello from ai-browser test\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        elif self.path == "/api/users":
            return self._send_json([
                {"email": e, "name": u["name"], "joined": u["joined"]}
                for e, u in USERS.items()
            ])
        elif self.path == "/api/me":
            if user is None:
                return self._redirect(location="/login")
            return self._send_json({"email": self._cookie(), "name": user["name"], "joined": user["joined"]})
        elif self.path == "/logout":
            return self._redirect(location="/", cookie="session=; Max-Age=0")
        else:
            body = render("Home", f"""
<p>Welcome to the ai-browser demo site.</p>
<ul>
  <li><a href="/signup">sign up</a> (name, email, password)</li>
  <li><a href="/login">log in</a></li>
  <li><a href="/users">users data</a> / <a href="/api/users">users JSON</a></li>
  <li><a href="/account">account</a></li>
</ul>
""")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        data = parse_qs(self.rfile.read(length).decode())

        if self.path == "/signup":
            email = (data.get("email") or [""])[0].strip().lower()
            pwd = (data.get("password") or [""])[0]
            confirm = (data.get("confirm") or [""])[0]
            name = (data.get("name") or [""])[0].strip()
            if not email or "@" not in email:
                return self._redirect(location="/signup?fail=email")
            if pwd != confirm:
                return self._redirect(location="/signup?fail=confirm")
            if email in USERS:
                return self._redirect(location="/signup?fail=taken")
            USERS[email] = {"name": name or email.split("@")[0], "email": email, "password": pwd, "joined": time.strftime("%Y-%m-%d")}
            return self._redirect(location="/account", cookie=self._set_session(email))

        if self.path == "/login":
            ident = (data.get("username") or [""])[0].strip().lower()
            pwd = (data.get("password") or [""])[0]
            for email, u in USERS.items():
                if ident in (email, email.split("@")[0], u["name"].lower()) and u["password"] == pwd:
                    return self._redirect(location="/account", cookie=self._set_session(email))
            return self._redirect(location="/login?failed=1")

        return self._redirect(location="/login")


def app_factory(port: int = PORT, host: str = HOST) -> http.server.ThreadingHTTPServer:
    """Create a demo server instance (usable in-process for tests)."""
    return http.server.ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    server = app_factory()
    print(f"demo site on http://{HOST}:{PORT}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass