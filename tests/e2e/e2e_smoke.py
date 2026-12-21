"""Browser end-to-end check (optional). Needs: pip install playwright, a running server, and Chrome.

    python tests/e2e/e2e_smoke.py [http://localhost:8000] [screenshot_dir]
"""
import os
import re
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp/shots"
CHROME = os.environ.get("CHROME_PATH", "/usr/bin/google-chrome")
os.makedirs(OUT, exist_ok=True)
problems = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        problems.append(msg)


def login(page, email, pw="password123"):
    page.goto(f"{BASE}/#/login")
    page.fill("#email", email)
    page.fill("#pw", pw)
    page.click("button[type=submit]")
    page.wait_for_selector("#logout")


def canvas_has_content(page):
    """True if the 3D stage is not a flat single colour (judged from a real screenshot; WebGL canvases cannot be read back reliably)."""
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(page.locator(".view3d-stage").screenshot())).convert("RGB").resize((64, 48))
    return len({(r >> 4, g >> 4, b >> 4) for r, g, b in img.getdata()}) > 12


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    ctx_a = browser.new_context(viewport={"width": 1360, "height": 900})
    ctx_b = browser.new_context(viewport={"width": 1100, "height": 800})
    a, b = ctx_a.new_page(), ctx_b.new_page()
    errors = []
    for pg in (a, b):
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

    # ---- browse
    a.goto(BASE)
    a.wait_for_selector(".movie-card")
    check(a.locator(".movie-card").count() >= 4, "movie list renders")
    a.screenshot(path=f"{OUT}/01_movies.png")

    login(a, "customer@MovieDay.dev")
    login(b, "customer2@MovieDay.dev")

    a.goto(f"{BASE}/#/")
    a.wait_for_selector(".movie-card")
    a.locator(".movie-card").first.click()
    a.wait_for_selector(".show-chip:not(.out)")
    a.screenshot(path=f"{OUT}/02_movie_detail.png")
    href = a.locator(".show-chip:not(.out)").first.get_attribute("href")
    show_url = f"{BASE}/{href}"
    a.locator(".show-chip:not(.out)").first.click()
    a.wait_for_selector(".seat")
    a.wait_for_selector("#dot.on", timeout=8000)
    check(True, "seat map loads and WebSocket goes live")
    a.wait_for_timeout(1200)
    check(canvas_has_content(a), "3D overview canvas draws real content")
    a.screenshot(path=f"{OUT}/03_seatmap_overview.png")

    # ---- 3D view from a seat
    seats = a.locator(".seat:not(.BOOKED):not(.LOCKED)")
    n = seats.count()
    target = seats.nth(int(n * 0.55))
    target.hover()
    a.wait_for_timeout(1400)
    info = a.inner_text("#info3d")
    check(bool(re.search(r"Seat [A-Z]\d+", info)) and "from the screen" in info, f"hovering a seat shows its view stats: {info.splitlines()[0] if info else ''!r}")
    check(canvas_has_content(a), "3D 'view from seat' canvas draws real content")
    a.locator(".view3d").screenshot(path=f"{OUT}/04_view_from_seat_mid.png")

    front = a.locator(".seat:not(.BOOKED):not(.LOCKED)").nth(3)
    front.hover(); a.wait_for_timeout(1000)
    a.locator(".view3d").screenshot(path=f"{OUT}/05_view_from_seat_front.png")
    back = a.locator(".seat:not(.BOOKED):not(.LOCKED)").nth(n - 4)
    back.hover(); a.wait_for_timeout(1000)
    a.locator(".view3d").screenshot(path=f"{OUT}/06_view_from_seat_back.png")
    check("from the screen" in a.inner_text("#info3d"), "view stats update for another seat")

    # ---- two customers, same seats
    b.goto(show_url)
    b.wait_for_selector("#dot.on", timeout=8000)
    pick = a.locator(".seat:not(.BOOKED):not(.LOCKED)")
    s1, s2 = pick.nth(n // 2), pick.nth(n // 2 + 1)
    id1, id2 = s1.get_attribute("data-id"), s2.get_attribute("data-id")
    s1.click(); s2.click()
    check("2 seat" in a.inner_text("#side").lower() or a.locator("#go").count() == 1, "selection shows summary and hold button")
    a.click("#go")
    a.wait_for_selector("#cd")
    check(True, "5 minute hold started with countdown: " + a.inner_text("#cd"))
    b.wait_for_selector(f'.seat[data-id="{id1}"].LOCKED', timeout=8000)
    check(True, "other customer's screen shows those seats LOCKED live (no refresh)")
    b.locator(f'.seat[data-id="{id1}"]').click()
    b.wait_for_timeout(400)
    check(b.locator(f'.seat[data-id="{id1}"].selected').count() == 0, "other customer cannot select a held seat")
    b.screenshot(path=f"{OUT}/07_other_customer_sees_lock.png")
    a.screenshot(path=f"{OUT}/08_payment_panel.png")

    # ---- pay: the "lost response" scenario, settled by webhook
    a.select_option("#scn", "timeout")
    a.click("#pay")
    a.wait_for_selector(".ticket", timeout=20000)
    check(True, "lost gateway response is settled automatically; tickets appear")
    check(a.locator(".ticket img").first.get_attribute("src").startswith("/api/tickets/qr/"), "ticket shows a QR image")
    b.wait_for_selector(f'.seat[data-id="{id1}"].BOOKED', timeout=8000)
    check(True, "other customer sees the seats become BOOKED live")
    check(a.locator(".toast.error").count() == 0, "buyer is NOT told their own seats were taken by someone else")
    a.screenshot(path=f"{OUT}/09_tickets.png", full_page=True)

    # ---- staff screens
    c = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
    login(c, "admin@MovieDay.dev", "admin123")
    c.goto(f"{BASE}/#/admin"); c.wait_for_selector(".stat-grid")
    check("All clear" in c.inner_text("main"), "admin integrity check is clear after the booking")
    c.screenshot(path=f"{OUT}/10_admin.png", full_page=True)

    gate = browser.new_context(viewport={"width": 1100, "height": 800}).new_page()
    login(gate, "checker1@MovieDay.dev")
    gate.goto(f"{BASE}/#/checker"); gate.wait_for_selector("#tok")
    gate.fill("#tok", "definitely-not-a-ticket"); gate.keyboard.press("Enter")
    gate.wait_for_selector(".scan-result.bad")
    check(True, "invalid QR is denied at the gate")
    gate.screenshot(path=f"{OUT}/11_checker.png")

    mob = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2).new_page()
    mob.goto(show_url); mob.wait_for_selector(".seat"); mob.wait_for_timeout(1200)
    mob.screenshot(path=f"{OUT}/12_mobile.png", full_page=True)
    overflow = mob.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
    check(not overflow, "no horizontal scrolling on a phone-sized screen")

    real_errors = [e for e in errors if "favicon" not in e and "409" not in e and "Failed to load resource" not in e]
    check(not real_errors, f"no JavaScript errors in the browser console {real_errors[:3]}")
    browser.close()

print("\nRESULT:", "ALL PASSED" if not problems else f"{len(problems)} FAILED")
sys.exit(1 if problems else 0)
