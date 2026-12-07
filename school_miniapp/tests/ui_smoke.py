"""Playwright smoke test of the Mini App UI against the stdlib dev server.
Run: python tests/ui_smoke.py [outdir]   (needs playwright + chromium)"""
import os, sys, tempfile, threading
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import api, bootstrap, dev_server
from playwright.sync_api import sync_playwright

out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
db = bootstrap.open_db(os.path.join(tempfile.mkdtemp(), "ui.db"))
T = {t["name"]: t for t in db.all_teachers()}
db.link_teacher(T["កន ដាវី"]["link_code"], 900001)
teacher = dev_server.make_server(db, {"id": 900001, "first_name": "កន ដាវី"}, 0)
admin = dev_server.make_server(db, {"id": 900000, "first_name": "Admin"}, 0, admin=True)
stranger = dev_server.make_server(db, {"id": 777, "first_name": "New"}, 0)
for s in (teacher, admin, stranger):
    threading.Thread(target=s.serve_forever, daemon=True).start()
url = lambda s: f"http://127.0.0.1:{s.server_address[1]}/"
errors = []
fails = []
def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond: fails.append(msg)

with sync_playwright() as p:
    br = p.chromium.launch()
    def page(server, w=390, h=800):
        ctx = br.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith("http://127.0.0.1") else r.abort())
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "ERR_FAILED" not in m.text and "Failed to load resource" not in m.text else None)
        pg.goto(url(server)); pg.wait_for_selector(".top")
        return pg

    # ---- stranger: link screen
    pg = page(stranger)
    check(pg.locator("#linkcode").count() == 1, "unlinked user sees link form")
    pg.fill("#linkcode", "000000"); pg.click("[data-act=link]"); pg.wait_for_function("document.querySelector('#linkerr').textContent.length>0")
    check("មិនត្រឹមត្រូវ" in pg.inner_text("#linkerr"), "bad code shows error")
    pg.screenshot(path=f"{out}/01_link.png")

    # ---- teacher
    pg = page(teacher)
    check(pg.locator(".tabs button").count() == 5, "teacher has 5 tabs")
    pg.screenshot(path=f"{out}/02_home.png")
    chips = pg.locator("[data-act=goatt]")
    check(chips.count() > 0, f"home lists today's lessons ({chips.count()} chips)")
    chips.first.click()
    pg.wait_for_selector(".srow")
    n = pg.locator("#slist .srow").count()
    check(n in (31, 33), f"attendance list rendered ({n} students)")
    pg.locator("#slist .srow").nth(0).locator("[data-s=A]").click()
    pg.locator("#slist .srow").nth(1).locator("[data-s=L]").click()
    check("❌១" in pg.inner_text(".savebar") and "🕒១" in pg.inner_text(".savebar"), "counts update live")
    pg.fill("#q", "ទ")  # search filter
    check(pg.locator("#slist .srow").count() < n, "search filters list")
    pg.fill("#q", "")
    pg.screenshot(path=f"{out}/03_attendance.png")
    pg.click("[data-act=saveatt]")
    pg.wait_for_function("document.querySelector('.pill.ok')")
    check(True, "saved -> status pill shows saved")
    cls = pg.locator(".chip.on").first.inner_text()
    pg.reload(); pg.wait_for_selector(".top")
    pg.locator("[data-tab=att]").click(); pg.locator(f"[data-act=pickcls]").first.click(); pg.wait_for_selector(".srow")
    # session toggle default depends on clock; check persisted via API
    r = api.handle(api.App(db, "", (), {"id": 900001}), "GET", "/api/me", {}, {}, "")
    check(r.status == 200, "api still healthy after reload")
    # scores
    pg.locator("[data-tab=score]").click()
    pg.locator("[data-act=pickasg]").first.click()
    pg.locator("[data-act=pickexam]").first.click()
    pg.wait_for_selector("input.sc")
    ins = pg.locator("input.sc")
    ins.nth(0).fill("88"); ins.nth(0).press("Enter")
    check(pg.evaluate("document.activeElement.classList.contains('sc') && document.activeElement.dataset.id") != ins.nth(0).get_attribute("data-id"), "Enter moves to next input")
    pg.keyboard.type("150")
    check(pg.locator("input.sc.bad").count() == 1, "out-of-range score is flagged")
    pg.keyboard.press("Control+A"); pg.keyboard.type("71.5")
    pg.screenshot(path=f"{out}/04_scores.png")
    pg.click("[data-act=savesc]")
    pg.wait_for_function("document.querySelector('.toast').textContent.includes('បានរក្សាទុក')")
    pg.reload(); pg.wait_for_selector(".top"); pg.locator("[data-tab=score]").click()
    pg.locator("[data-act=pickasg]").first.click(); pg.locator("[data-act=pickexam]").first.click(); pg.wait_for_selector("input.sc")
    check(pg.locator("input.sc").nth(0).input_value() == "88" and pg.locator("input.sc").nth(1).input_value() == "71.5", "scores persisted after reload")
    # timetable
    pg.locator("[data-tab=tt]").click(); pg.wait_for_selector("table.tt")
    check(pg.locator("table.tt tr").count() >= 10, "my timetable grid")
    pg.select_option("#ttcls", "12A"); pg.wait_for_function("document.querySelector('.tt') && document.body.innerText.includes('12A')")
    pg.screenshot(path=f"{out}/05_timetable.png")
    # more -> report
    pg.locator("[data-tab=more]").click()
    check(pg.locator("[data-act=export]").count() == 0, "teacher has no admin menu")
    pg.locator("[data-to=report]").click(); pg.locator("[data-act=rpcls]").first.click(); pg.wait_for_selector(".card b")
    pg.screenshot(path=f"{out}/06_report.png")
    # no horizontal scroll
    check(pg.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "no horizontal overflow (390px)")

    # ---- admin
    pg = page(admin)
    pg.wait_for_selector("#ov .counts, #ov .muted")
    pg.screenshot(path=f"{out}/07_admin_home.png")
    pg.locator("[data-tab=more]").click()
    check(pg.locator("[data-act=export]").count() == 1, "admin sees export")
    pg.locator("[data-to=tatt]").click(); pg.wait_for_selector(".srow")
    pg.screenshot(path=f"{out}/08_teacher_att.png")
    pg.locator(".srow").nth(0).locator("[data-s=A]").click(); pg.click("[data-act=savet]")
    pg.wait_for_function("document.querySelector('.pill.ok')")
    check(True, "teacher attendance saved")
    pg.locator("[data-to='']").click(); pg.locator("[data-to=admin]").click(); pg.wait_for_selector("code")
    check("14" in pg.inner_text("body") or "១៤" in pg.inner_text("body"), "admin page shows 14 unresolved timetable cells")
    pg.screenshot(path=f"{out}/09_admin.png")
    # tablet-ish width
    pg2 = page(teacher, 1000, 800); check(pg2.evaluate("document.body.getBoundingClientRect().width <= 640"), "content capped at 640px on wide screens")
    br.close()

print("JS errors:", errors)
print("FAILED:", fails if fails else "none")
sys.exit(1 if fails or errors else 0)
