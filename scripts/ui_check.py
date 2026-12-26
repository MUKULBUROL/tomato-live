"""Drive the console in a real browser: the first-run demo, every screen, the
guided run through the UI, two widths, and the console log.

    python3 scripts/ui_check.py --base http://localhost:8000 --out /tmp/ui

Uses the system Chrome, so no browser download is needed.
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def run(base: str, out: Path, width: int, height: int, label: str) -> list:
    problems = []
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--no-sandbox"])
        context = browser.new_context(viewport={"width": width, "height": height})
        page = context.new_page()
        console_errors = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))

        page.goto(base, wait_until="networkidle")
        page.wait_for_timeout(1200)
        page.screenshot(path=str(out / f"{label}-01-first-load.png"), full_page=False)

        if page.locator("#demo").is_visible():
            page.screenshot(path=str(out / f"{label}-02-demo-open.png"), full_page=False)
            page.click("#close-demo")
            page.wait_for_timeout(300)
            if page.locator("#demo").is_visible():
                problems.append("the demo drawer did not close")
        else:
            problems.append("the first-run demo did not appear on a cold load")

        for name in ["orders", "riders", "dispatch", "tracking", "payments", "support", "api"]:
            page.click(f'.nav-item[data-screen="{name}"]')
            page.wait_for_timeout(600)
            page.screenshot(path=str(out / f"{label}-03-{name}.png"), full_page=True)
            heading = page.locator(f"#screen-{name} h1").inner_text()
            if not heading:
                problems.append(f"{name}: no heading rendered")

        page.click("#open-demo")
        page.wait_for_timeout(400)
        page.click("#run-demo")
        # the guided run makes real calls, including a 30 second offer window in the worst case
        page.wait_for_timeout(25000)
        steps = page.locator(".step")
        total = steps.count()
        done = page.locator(".step.done").count()
        failed = page.locator(".step.failed").count()
        page.screenshot(path=str(out / f"{label}-04-demo-run.png"), full_page=True)
        if total != 8:
            problems.append(f"expected 8 steps, found {total}")
        if failed:
            problems.append(f"{failed} guided steps failed")
        if done < 7:
            problems.append(f"only {done} of {total} steps completed")

        orders = page.locator("#orders-table tbody tr").count()
        if orders == 0:
            problems.append("no orders visible in the table after the guided run")

        for text in console_errors:
            if "favicon" in text.lower():
                continue
            problems.append(f"console error: {text[:160]}")

        browser.close()
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8000")
    parser.add_argument("--out", default="/tmp/ui")
    parser.add_argument("--only", choices=["laptop", "phone"], default=None)
    args = parser.parse_args()
    out = Path(args.out)

    problems = []
    if args.only in (None, "laptop"):
        problems += run(args.base, out, 1440, 900, "laptop")
    if args.only in (None, "phone"):
        problems += run(args.base, out, 390, 844, "phone")

    print("screenshots:", sorted(p.name for p in out.glob("*.png")))
    if problems:
        print("\nPROBLEMS")
        for problem in problems:
            print(" -", problem)
        return 1
    print("\nno problems found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
