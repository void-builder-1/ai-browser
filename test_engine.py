"""Full test suite for ai-browser engine. Runs demo server in-process."""
import os
import sys
import threading
import time

sys.path.insert(0, ".")
sys.path.insert(0, "aibrowser")

from demo_server import app_factory

def start_demo():
    srv = app_factory(8080)
    srv.serve_forever()

threading.Thread(target=start_demo, daemon=True).start()
time.sleep(1)

PASS = 0
FAIL = 0

def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✓ {name}")
    else:
        FAIL += 1
        print(f"  ✗ {name} {detail}")

from aibrowser.engine import Browser

b = Browser()

TMP = os.path.expanduser("~/.ai-browser/tests")
os.makedirs(TMP, exist_ok=True)

print("== 1. Navigation ==")
r = b.navigate("http://127.0.0.1:8080/")
check("navigate home", "TITLE" in r, r[:200])
check("has links", "LINKS" in r)

print("== 2. Login page ==")
r = b.navigate("http://127.0.0.1:8080/login")
check("login page", "FORM" in r, r[:200])
check("analyze detects login", "Login form detected" in b.analyze_page())

print("== 3. Auto login ==")
r = b.auto_login("admin", "secret")
check("auto login works", "Logged in securely" in r and "account" in r.lower(), r[:400])
check("session cookie saved", b.get_cookies() != "No cookies", b.get_cookies())

print("== 4. Credential vault ==")
r = b.save_credentials("http://127.0.0.1:8080", "admin@test.com", "admin", "secret")
check("save credentials", "Saved" in r, r)
r = b.get_credentials("127.0.0.1:8080")
check("get credentials", "admin" in r, r)
r = b.list_credentials()
check("list credentials", "127.0.0.1:8080" in r, r)

print("== 5. Signup flow ==")
b.navigate("http://127.0.0.1:8080/signup")
r = b.auto_signup("newuser@test.com", "pass123", "New User")
check("auto signup", "newuser@test.com" in r and "New User" in r, r[:300])

print("== 6. Tabs ==")
r = b.new_tab("http://127.0.0.1:8080/")
check("new tab", "Tab 2" in r, r)
r = b.switch_tab("1")
check("switch tab", "Switched to tab 1" in r, r)
r = b.list_tabs()
check("list tabs", "▶" in r and "[1]" in r, r)
r = b.close_tab("2")
check("close tab", "Closed tab 2" in r, r)

print("== 7. Macros ==")
r = b.record_start("test_flow")
check("record start", "Recording started" in r, r)
b.navigate("http://127.0.0.1:8080/login")
b.fill("1.1", "admin")
b.fill("1.2", "secret")
b.submit("1")
r = b.record_stop()
check("record stop", "saved" in r.lower(), r)
r = b.macro_list()
check("macro list", "test_flow" in r, r)
r = b.macro_run("test_flow")
check("macro run", "finished" in r.lower(), r[-300:])
r = b.macro_rm("test_flow")
check("macro rm", "Deleted" in r, r)

print("== 8. Data ops ==")
r = b.fetch("http://127.0.0.1:8080/api/status")
check("fetch api", "Status:" in r and "200" in r, r[:200])
r = b.extract("a")
check("extract links", "Extracted" in r, r)
r = b.save_page(os.path.join(TMP, "test_page.html"))
check("save page", "Saved" in r, r)
r = b.download("http://127.0.0.1:8080/static/test.txt", os.path.join(TMP, "test_dl.txt"))
check("download", "Saved" in r, r)

print("== 9. Cookies ==")
r = b.set_cookie("test_cookie", "hello")
check("set cookie", "Cookie set" in r, r)
r = b.get_cookies()
check("get cookies", "test_cookie" in r, r)
r = b.clear_cookies()
check("clear cookies", "cleared" in r, r)

print("== 10. History ==")
b.navigate("http://127.0.0.1:8080/login")
b.navigate("http://127.0.0.1:8080/signup")
r = b.back()
check("back", "Loaded from" in r, r)
r = b.forward()
check("forward", "Loaded from" in r, r)
r = b.history_summary()
check("history summary", "login" in r, r)

print("== 11. Wait / status ==")
r = b.wait(0.1)
check("wait", "Waited" in r, r)
r = b.status()
check("status", "ai-browser status" in r, r)
r = b.js_status()
check("js status", "JavaScript" in r, r)

print("== 12. Performance features ==")
b.navigate("http://127.0.0.1:8080/")
r = b.cache_stats()
check("cache stats", "Page cache" in r, r)
b.navigate("http://127.0.0.1:8080/login")
b.back()
b.forward()
b.navigate("http://127.0.0.1:8080/")
r = b.find_text("Welcome to the ai-browser demo")
check("find_text", "Found" in r and "Welcome" in r, r)
r = b.find_text("nonexistent-phrase-xyz")
check("find_text miss", "not found" in r, r)
r = b.wait_for_text("Welcome", timeout=3, interval=0.3)
check("wait_for_text", "Found" in r, r)
r = b.cache_clear()
check("cache clear", "cleared" in r, r)

print(f"\n=== RESULTS: {PASS} passed, {FAIL} failed ===")
sys.exit(1 if FAIL else 0)
