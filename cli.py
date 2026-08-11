"""Interactive terminal browser for humans.

Usage:
    python cli.py [url]

Commands at the prompt:
    open <url>      navigate
    links           list links
    forms           list forms
    click <n|text>  click a link
    fill <f.f> <v>  fill form field (form.field index)
    submit [n]      submit a form
    back / fwd      history navigation
    reload          reload page
    cookies         show cookies
    clear           clear cookies
    history         show history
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
links           list links on this page
forms           list forms on this page
click <target>  click a link (by number or text)
fill <f.f> <v>  fill form field, e.g. fill 1.2 myuser
submit [n]      submit form n (default 1)
back / fwd      go back / forward
reload          reload the current page
cookies         show session cookies
clearcookies    erase all cookies (logout)
history         show navigation history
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
            elif cmd == "raw":
                console.print(browser.read_page(raw=True)[:4000])
            else:
                console.print(f"unknown command: {cmd} (type help)")
        except Exception as e:  # noqa: BLE001
            console.print(f"[red]error:[/red] {e}")


if __name__ == "__main__":
    main()