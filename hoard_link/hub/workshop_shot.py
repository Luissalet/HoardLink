"""Runs on a Spark with the test browser: ``shot.py order.json picture.png``. Says what the page complained about and whether it overflows."""
import json
import sys

from playwright.sync_api import sync_playwright

o = json.load(open(sys.argv[1], encoding="utf-8"))
phone = bool(o.get("phone"))
width, height = (int(n) for n in o["size"].lower().split("x")) if o.get("size") else ((390, 844) if phone else (1440, 900))
errors = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_context(viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone, device_scale_factor=2 if phone else 1, locale="es-ES",
                               color_scheme="light" if o.get("light") else "dark").new_page()
    page.on("pageerror", lambda e: errors.append(str(e)[:300]))
    page.on("console", lambda m: errors.append(m.text[:300]) if m.type == "error" else None)
    if o.get("light"):
        page.add_init_script("addEventListener('DOMContentLoaded',()=>document.documentElement.dataset.theme='light')")
    page.goto(o["url"], wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(float(o.get("wait_s") or 1) * 1000)
    said = None
    if o.get("steps"):
        said = page.evaluate("async () => {" + o["steps"] + "}")
        page.wait_for_timeout(600)
    over = page.evaluate("document.documentElement.scrollWidth - innerWidth")
    page.screenshot(path=sys.argv[2], full_page=bool(o.get("whole")))
    browser.close()
print("@@page " + json.dumps({"errors": errors[:8], "overflow": over, "result": said}, ensure_ascii=False, default=str))
