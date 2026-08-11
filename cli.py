"""Interactive terminal browser for humans.

Usage:
    python cli.py [url]

Commands at the prompt:
    open <url>      navigate
    tabs            list tabs
    tab <n>         switch to tab
    tabnew [url]    open new tab (optionally navigate it)
    tabclose [n]    close a tab
    links           list links
    forms           list forms
    click <n|text>  click a link
    fill <f.f> <v>  fill form field (form.field index)
    check <f.f>     check a checkbox / radio
    select <f.f> <v>  choose a select option
    submit [n]      submit a form
    login <u> <p>   auto login
    signup <email> <pass> [name]   auto signup
    analyze         detect login/signup/captcha/2fa on current page
    vault           list stored credentials
    vaultsave <site> <email> <user> <pass>   store credentials
    vaultget <domain>   show credentials for a domain
    vaultdel <domain>   delete credentials for a domain
    vlogin <domain>     login using vault credentials
    mail            create disposable inbox
    mailmsgs        list inbox messages
    mailread <id>   read a message
    mailcode <id>   extract verification code from a message
    fetch <url>     read raw data (HTML/JSON/API)
    save [file]     save current page to disk
    download <url> [file]   download bytes to disk
    grab <css>      extract data by CSS selector
    grabjson <css> [attr]   extract structured JSON
    record <name>   start recording a process (macro)
    stop            stop recording
    run <name>      replay a recorded process
    macros          list macros  |  macro rm <name>
    back / fwd      history navigation
    reload          reload page
    cookies         show cookies
    clear           clear cookies
    history         show history
    js              enable/disable JavaScript engine
    shot [file]     screenshot (needs JS engine)
    proxy <url>     set proxy (empty to clear)
    status          overall browser status
    raw             dump raw HTML
    url / title     show current
    quit / exit     leave
"""

from __future__ import annotations

import sys

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from aibrowser.engine import Browser

console = Console()
browser = Browser()

HELP = """\
open <url>      navigate to a URL
tabs            list open tabs
tab <n>         switch to tab n
tabnew [url]    open a new tab (optionally open a URL in it)
tabclose [n]    close tab n (default: active tab)
links           list links on this page
forms           list forms on this page
click <target>  click a link (by number or text)
fill <f.f> <v>  fill form field, e.g. fill 1.2 myuser
check <f.f>     check a checkbox or select a radio
select <f.f> <v>  choose a select option
submit [n]      submit form n (default 1)
login <u> <p>   auto-find the login form and log in
signup <e> <p> [name]   auto-find the signup form (email) and sign up
analyze         analyze page: detect login/signup/captcha/2fa
vault           list stored credentials
vaultsave <site> <email> <user> <pass>   store credentials
vaultget <domain>   show stored credentials for a domain
vaultdel <domain>   delete stored credentials
vlogin <domain>     auto-login using vault credentials
mail            create a disposable email inbox
mailmsgs        list disposable inbox messages
mailread <id>   read a message from the inbox
mailcode <id>   extract a verification code (OTP) from a message
    fetch <url>     read raw data: HTML, JSON APIs, CSV, text
    find <text>     search the page's visible text
    waitfor <t> [s]   reload until text appears (default 15s)
    cache           show page cache stats | cache clear
    save [file]     save the current page HTML to disk
download <url> [file]   download raw bytes to a file
grab <css>      extract data from the page by CSS selector
grabjson <css> [attr]   extract structured JSON from the page
record <name>   start recording a process (macro)
stop            stop recording and save the macro
run <name>      replay a recorded macro
macros          list recorded macros
macro rm <name> delete a macro
back / fwd      go back / forward
reload          reload the current page
cookies         show session cookies
clearcookies    erase all cookies (logout)
history         show navigation history
js on|off|status   enable/disable the JavaScript engine (Playwright)
shot [file]     take a screenshot (requires JS engine)
proxy <url>     set an HTTP/SOCKS proxy (empty to clear)
status          show overall browser status
url             show current URL
title           show page title
raw             dump raw HTML of the page
help            this help
quit            exit the browser
"""


def show_page(text: str, title: str = "ai-browser") -> None:
    console.print(Panel(Text(text), title=title, border_style="cyan", expand=False))


def main() -> None:
    if len(sys.argv) > 1:
        show_page(browser.navigate(sys.argv[1]))
    console.print("[bold cyan]ai-browser[/bold cyan] — type [bold]help[/bold] for commands, [bold]quit[/bold] to exit.")
    while True:
        try:
            line = input("aibrowser> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nbye.")
            break
        if not line:
            continue
        cmd, _, rest = line.partition(" ")
        rest = rest.strip()
        try:
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd in ("help", "?"):
                console.print(HELP)
            elif cmd in ("open", "nav", "go", "url"):
                if rest:
                    show_page(browser.navigate(rest))
                else:
                    console.print(browser.get_url())
            elif cmd == "links":
                console.print(browser.list_links())
            elif cmd == "forms":
                console.print(browser.list_forms())
            elif cmd == "click":
                show_page(browser.click(rest)) if rest else console.print("click <target>")
            elif cmd == "fill":
                f, _, v = rest.partition(" ")
                console.print(browser.fill(f, v.strip('"')))
            elif cmd == "check":
                console.print(browser.check(rest)) if rest else console.print("check <f.f>")
            elif cmd == "select":
                f, _, v = rest.partition(" ")
                console.print(browser.select(f, v.strip('"')))
            elif cmd == "submit":
                show_page(browser.submit(rest or "1"))
            elif cmd == "back":
                show_page(browser.back())
            elif cmd in ("fwd", "forward"):
                show_page(browser.forward())
            elif cmd == "reload":
                show_page(browser.reload())
            elif cmd == "cookies":
                console.print(browser.get_cookies())
            elif cmd == "clearcookies":
                console.print(browser.clear_cookies())
            elif cmd == "history":
                console.print(browser.history_summary())
            elif cmd == "title":
                console.print(browser.get_title())
            elif cmd == "analyze":
                console.print(browser.analyze_page())
            elif cmd == "status":
                console.print(browser.status())
            elif cmd == "raw":
                console.print(browser.read_page(raw=True)[:4000])
            elif cmd == "tabs":
                console.print(browser.list_tabs())
            elif cmd == "tab":
                show_page(browser.switch_tab(rest)) if rest else console.print("tab <n>")
            elif cmd in ("tabnew", "newtab"):
                show_page(browser.new_tab(rest))
            elif cmd in ("tabclose", "close"):
                console.print(browser.close_tab(rest))
            elif cmd in ("login", "log-in"):
                flds = rest.split()
                if len(flds) >= 2:
                    show_page(browser.auto_login(flds[0], " ".join(flds[1:])))
                else:
                    console.print("login <username> <password>")
            elif cmd in ("signup", "register"):
                flds = rest.split()
                if len(flds) >= 2:
                    show_page(browser.auto_signup(flds[0], flds[1], " ".join(flds[2:])))
                else:
                    console.print("signup <email> <password> [name]")
            elif cmd == "vault":
                console.print(browser.list_credentials())
            elif cmd == "vaultsave":
                parts = rest.split()
                if len(parts) >= 3:
                    site, email, user = parts[0], parts[1], parts[2]
                    pw = " ".join(parts[3:])
                    console.print(browser.save_credentials(site, email, user, pw))
                else:
                    console.print("vaultsave <site> <email> <username> <password>")
            elif cmd == "vaultget":
                console.print(browser.get_credentials(rest)) if rest else console.print("vaultget <domain>")
            elif cmd == "vaultdel":
                console.print(browser.delete_credentials(rest)) if rest else console.print("vaultdel <domain>")
            elif cmd == "vlogin":
                show_page(browser.auto_login_vault(rest)) if rest else console.print("vlogin <domain>")
            elif cmd == "mail":
                console.print(browser.email_create())
            elif cmd == "mailmsgs":
                console.print(browser.email_messages())
            elif cmd == "mailread":
                console.print(browser.email_read(rest)) if rest else console.print("mailread <message_id>")
            elif cmd == "mailcode":
                console.print(browser.email_code(rest)) if rest else console.print("mailcode <message_id>")
            elif cmd == "fetch":
                show_page(browser.fetch(rest)) if rest else console.print("fetch <url>")
            elif cmd in ("find", "search"):
                console.print(browser.find_text(rest)) if rest else console.print("find <text>")
            elif cmd == "waitfor":
                parts = rest.split()
                if parts:
                    console.print(browser.wait_for_text(parts[0], parts[1] if len(parts) > 1 else "15"))
                else:
                    console.print("waitfor <text> [timeout]")
            elif cmd == "cache":
                if rest == "clear":
                    console.print(browser.cache_clear())
                else:
                    console.print(browser.cache_stats())
            elif cmd == "save":
                console.print(browser.save_page(rest or "aibrowser_latest.html"))
            elif cmd == "download":
                parts = rest.split()
                if parts:
                    console.print(browser.download(parts[0], " ".join(parts[1:]) if len(parts) > 1 else ""))
                else:
                    console.print("download <url> [file]")
            elif cmd in ("grab", "extract"):
                console.print(browser.extract(rest)) if rest else console.print("grab <css selector>")
            elif cmd == "grabjson":
                parts = rest.split()
                if parts:
                    console.print(browser.extract_json(parts[0], parts[1] if len(parts) > 1 else "data"))
                else:
                    console.print("grabjson <css> [attr]")
            elif cmd == "record":
                show_page(browser.record_start(rest)) if rest else console.print("record <name>")
            elif cmd in ("stop",):
                console.print(browser.record_stop())
            elif cmd == "run":
                show_page(browser.macro_run(rest)) if rest else console.print("run <name>")
            elif cmd in ("macros",):
                console.print(browser.macro_list())
            elif cmd == "macro":
                parts = rest.split()
                if parts and parts[0] == "rm" and len(parts) >= 2:
                    console.print(browser.macro_rm(parts[1]))
                else:
                    console.print("macro rm <name>")
            elif cmd == "js":
                if rest in ("on", "enable"):
                    console.print(browser.enable_js())
                elif rest in ("off", "disable"):
                    console.print(browser.disable_js())
                else:
                    console.print(browser.js_status())
            elif cmd in ("shot", "screenshot"):
                console.print(browser.screenshot(rest or ""))
            elif cmd == "proxy":
                console.print(browser.set_proxy(rest))
            else:
                console.print(f"unknown command: {cmd} (type help)")
        except Exception as e:  # noqa: BLE001
            console.print(f"[red]error:[/red] {e}")


if __name__ == "__main__":
    main()
