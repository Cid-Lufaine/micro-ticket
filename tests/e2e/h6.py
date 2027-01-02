"""Milestone H6 with a real browser: registration → login → queue → seats → payment → my tickets,
token renewal without interruption, expired session, R2, password recovery and change, logout.

Started by scripts/verify_h6.sh, which reads the recovery link from auth-service's log when asked.
"""
import base64
import re
import json
import time
import urllib.request
import uuid
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE, OUT = "https://traefik", Path("/out")
demo = json.loads(Path("/demo/demo.json").read_text(encoding="utf-8"))
EVENT = demo["events"][0]  # published by verify_h6.sh (seeder event)
EMAIL = f"new-{uuid.uuid4().hex[:8]}@ticketguard.test"
PASSWORD, SEED_PASSWORD = "My-Test-Password1!", "TicketGuard2026"
LOGIN_NEXT = re.compile(r".*/login\.html\?next=.*")
expect.set_options(timeout=15_000)


def ok(text: str) -> None:
    print(f"OK  {text}", flush=True)


def need(condition, text: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {text}")
    ok(text)


def faults(**values) -> None:
    base = {"mode": "normal", "approval_rate": 1, "delay_min_ms": 100, "delay_max_ms": 500}
    urllib.request.urlopen(urllib.request.Request(
        "http://psp-sim:8000/psp/admin/faults", json.dumps(base | values).encode(),
        {"Content-Type": "application/json"}), timeout=5).read()


def reset_link(address: str) -> str:
    """The shell looks for the link in auth-service's log (mails are written to the log, SAD 1.2)."""
    (OUT / "mail.want").write_text(address)
    deadline = time.monotonic() + 30
    while not (OUT / "mail.txt").exists():
        if time.monotonic() > deadline:
            raise SystemExit("FAILED: nobody read auth-service's log")
        time.sleep(0.2)
    return (OUT / "mail.txt").read_text().strip()


def session(page: Page) -> dict:
    return page.evaluate("JSON.parse(sessionStorage.getItem('ticketguard'))")


def patch_auth(page: Page, **values) -> None:
    page.evaluate("""(v) => {
        const s = JSON.parse(sessionStorage.getItem('ticketguard'));
        Object.assign(s.auth, v);
        sessionStorage.setItem('ticketguard', JSON.stringify(s));
    }""", values)
    page.reload()  # core.js reads the session on load


def expired_copy(token: str) -> str:
    """Same user with exp in the past: the signature no longer matches either, so every service answers 401."""
    header, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["exp"] = int(time.time()) - 60
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{header}.{body}.{signature}"


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors: list[str] = []

    def new_page(name: str) -> Page:
        context = browser.new_context(ignore_https_errors=True, locale="es-MX",
                                      viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(f"{name}: {e}"))
        page.on("dialog", lambda d: d.accept())
        return page

    def find_event(page: Page) -> None:
        """The shop shows 24 events by date: with many test events, the new one is on a later page."""
        card = page.locator(f"#event-{EVENT['event_id']}")
        for _ in range(20):
            page.wait_for_selector("#events > li")
            page.wait_for_timeout(300)
            if card.count() or not page.locator("#more").is_visible():
                break
            page.click("#more")
        expect(card).to_be_visible()

    def login(page: Page, address: str, password: str, *, here: bool = False) -> None:
        if not here:  # here: already on login.html?next=...
            page.goto(BASE + "/login.html")
        page.fill("#email", address)
        page.fill("#password", password)
        page.click("#submit")

    def shot(page: Page, name: str) -> None:
        page.screenshot(path=str(OUT / f"{name}.png"))

    join = f"#event-{EVENT['event_id']} button.primary"
    faults()

    # --- Registration and purchase --------------------------------------------------------------
    page = new_page("new")
    page.goto(BASE + "/")
    # --- Filters of the shop ----------------------------------------------------------
    for shape, seats in (("grand_stadium", "20,000"), ("stadium", "5,448")):
        with page.expect_response(lambda r, s=shape: f"shape={s}" in r.url) as info:
            page.select_option("#shape", shape)
        need(info.value.json()["items"] and {e["venue"]["shape"] for e in info.value.json()["items"]} == {shape},
             f"filter by venue: only {shape} ({seats} seats)")
    page.select_option("#shape", "")
    today = page.get_attribute("#from", "min")
    later, latest = (f"{int(today[:4]) + n}-06-15" for n in (1, 2))
    need(today == page.get_attribute("#to", "min") == time.strftime("%Y-%m-%d", time.gmtime(time.time() - 6 * 3600)),
         "filter by date: neither field offers a day before today")
    page.fill("#to", later)
    page.fill("#from", latest)
    need(page.get_attribute("#to", "min") == latest and page.input_value("#to") == "",
         "filter by date: \"To\" starts at \"From\", and an earlier one is cleared")
    page.fill("#to", later)
    page.locator("#to").blur()
    need(page.input_value("#to") == latest, "filter by date: a typed \"To\" before \"From\" becomes \"From\"")
    page.fill("#from", "2020-01-01")
    page.locator("#from").blur()
    need(page.input_value("#from") == today, "filter by date: a typed past day becomes today")
    for field, year in (("#from", later[:4]), ("#to", latest[:4])):
        page.fill(field, "")
        page.focus(field)
        for key in "0615" + year:
            page.keyboard.press(key)
    page.locator("#to").blur()
    need((page.input_value("#from"), page.input_value("#to")) == (later, latest),
         "filter by date: a range can be typed key by key")
    page.focus("#to")
    for key in "0101" + later[:4]:
        page.keyboard.press(key)
    page.locator("#to").blur()
    need(page.input_value("#to") == later, "filter by date: editing \"To\" to a day before \"From\" also becomes \"From\"")
    page.goto(BASE + "/?from=2020-01-01")
    page.reload()
    page.wait_for_selector("#events > li")
    need(page.input_value("#from") == "", "filter by date: an old link does not bring past days")
    page.goto(BASE + "/")
    find_event(page)
    expect(page.locator(f"#event-{EVENT['event_id']}")).to_contain_text(EVENT["city"])
    expect(page.locator("#who")).to_contain_text("Log in")
    page.click(join)
    page.wait_for_url(LOGIN_NEXT)
    ok("without a session, \"Join queue\" leads to login")
    page.click("text=Create account")
    page.fill("#email", EMAIL)
    page.fill("#password", PASSWORD)
    page.fill("#confirm", "something-different")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("do not match")
    page.fill("#confirm", PASSWORD)
    shot(page, "1-registration")
    page.click("#submit")
    # A new account has to do the simulated email and ID check before the queue.
    page.wait_for_url("**/profile.html")
    page.click("#btn-send-email-code")
    page.fill("#email-code-input", page.locator("#email-code-secret").text_content().split()[-1])
    page.click("#btn-confirm-email")
    expect(page.locator("#email-verify-pill")).to_contain_text("Verified")
    page.click("#btn-verify-id")
    page.fill("#verify-doc-number", "TEST-123456")
    page.check("#verify-consent")
    page.click("#tg-verify-backdrop button[type=submit]")
    expect(page.locator("#id-verify-pill")).to_have_text("Validating")
    need(not page.locator("#btn-go-buy").is_visible(), "new account: it cannot buy while its ID is being validated")
    page.evaluate("""() => {  // the 2 minutes of waiting are over
        const key = Object.keys(localStorage).find((k) => k.startsWith('ticketguard-id-verify:'));
        localStorage.setItem(key, JSON.stringify({ ...JSON.parse(localStorage.getItem(key)), verifyingUntil: Date.now() - 1 }));
    }""")
    page.reload()
    expect(page.locator("#btn-go-buy")).to_be_visible()
    ok("new account: email and ID checked in the profile (simulated)")
    page.goto(BASE + "/queue.html")
    expect(page.locator("#username")).to_have_text(EMAIL.split("@")[0])
    ok("registration: enters logged in, goes back to the chosen queue and shows their name")
    page.wait_for_url("**/seats.html", timeout=90_000)  # the page moves on by itself: read the session once it has
    ok("admitted in the queue")
    s = session(page)["auth"]
    need(s["user"]["verified"] and s["refresh"] and s["accessExp"] - time.time() * 1000 > 800_000,
         "auth-service's tokens stored in the tab (15 min access and refresh)")
    # Renewal without interruption: the access token expires in 1 s and the next call renews it.
    # (The periodic poll of the screen or the hold, whichever comes first, triggers the renewal.)
    with page.expect_response(lambda r: r.url.endswith("/v1/auth/refresh")) as refresh:
        with page.expect_response(
                lambda r: r.url.endswith("/v1/holds") and r.request.method == "POST") as hold:
            patch_auth(page, accessExp=int(time.time() * 1000) + 1_000)
            page.click("#zones button >> nth=0")
            page.click("#Z1-R01-S01")
            page.click("#hold")
    need(refresh.value.status == 200 and hold.value.status == 201,
         "renewal before expiring: refresh 200 and the hold goes on (201)")
    page.wait_for_url("**/checkout.html*")
    # An unexpected 401 (token already expired): the first call after reloading gets it, renews and is repeated.
    statuses = []
    page.on("response", lambda r: statuses.append((r.url.split("?")[0].rsplit("/", 1)[-1], r.status))
            if "/v1/" in r.url else None)
    patch_auth(page, access=expired_copy(session(page)["auth"]["access"]),
               accessExp=int(time.time() * 1000) + 600_000)
    page.fill("#card-name", "Test Buyer")
    page.fill("#card-number", "4532123456789012")
    page.select_option("#card-exp-month", "12")
    page.select_option("#card-exp-year", index=2)
    page.fill("#card-cvv", "123")
    page.click("#pay")
    page.wait_for_url("**/order.html*")
    expect(page.locator("#paid")).to_be_visible(timeout=30_000)
    i = next((n for n, (_, code) in enumerate(statuses) if code == 401), None)
    need(i is not None and statuses[i + 1] == ("refresh", 200) and statuses[i + 2] == (statuses[i][0], 200)
         and ("checkout", 200) in statuses,
         f"401 for an expired token: it is renewed, the call is repeated and the payment ends unnoticed {statuses}")
    shot(page, "2-paid")
    page.click("text=See my tickets")
    expect(page.locator("#list li", has_text=EVENT["name"])).to_have_count(1)
    ok("complete flow from registration: the ticket appears in \"My tickets\"")

    # --- Expired session -----------------------------------------------------------------
    patch_auth(page, refresh="x" * 43, accessExp=0)
    page.wait_for_url(re.compile(r".*/login\.html\?next=%2Ftickets\.html$"))
    expect(page.locator("#notice")).to_contain_text("session ended")
    ok("refresh token rejected: login again, keeping the destination page")
    login(page, EMAIL, PASSWORD, here=True)
    page.wait_for_url("**/tickets.html")
    patch_auth(page, refreshExp=int(time.time() * 1000) - 1)
    page.goto(BASE + "/account.html")
    page.wait_for_url(LOGIN_NEXT)
    ok("refresh token expired: login screen")

    # --- Password change -----------------------------------------------------------------
    login(page, EMAIL, PASSWORD, here=True)
    page.wait_for_url("**/account.html")
    expect(page.locator("#email")).to_have_text(EMAIL)
    page.fill("#current", "wrong-password")
    page.fill("#password", "Changed-Password1!")
    page.fill("#confirm", "Changed-Password1!")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("current password is not correct")
    page.fill("#current", PASSWORD)
    page.fill("#password", "Changed-Password1!")
    page.fill("#confirm", "Changed-Password1!")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("Password changed")
    page.goto(BASE + "/tickets.html")
    expect(page.locator("#list li")).to_have_count(1)
    ok("password change: the tab keeps its session")

    # --- Recovery ------------------------------------------------------------------------
    other = new_page("recover")
    other.goto(BASE + "/forgot.html")
    other.fill("#email", EMAIL)
    other.click("#submit")
    expect(other.locator("#sent")).to_be_visible()
    link = reset_link(EMAIL)
    need(link.startswith("https://localhost/reset.html?token="), "the recovery link is in the log")
    other.goto(link.replace("https://localhost", BASE))
    other.fill("#password", "Recovered-Password2!")
    other.fill("#confirm", "Recovered-Password2!")
    other.click("#submit")
    other.wait_for_url("**/login.html")
    expect(other.locator("#notice")).to_contain_text("Password changed")
    login(other, EMAIL, "Changed-Password1!")
    expect(other.locator("#notice")).to_contain_text("is not correct")
    login(other, EMAIL, "Recovered-Password2!")
    other.wait_for_url(BASE + "/")
    other.goto(link.replace("https://localhost", BASE))
    other.fill("#password", "Another-Password3!")
    other.fill("#confirm", "Another-Password3!")
    other.click("#submit")
    expect(other.locator("#notice")).to_contain_text("expired or was already used")
    ok("recovery: the link changes the password only once and the old one stops working")

    # --- R2 -------------------------------------------------------------------------------
    pending = new_page("unverified")
    login(pending, "unverified@ticketguard.test", SEED_PASSWORD)
    pending.wait_for_url(BASE + "/")
    find_event(pending)
    pending.click(join)
    expect(pending.locator("#tg-verify-gate-backdrop")).to_contain_text("Blocked by server")
    pending.goto(BASE + "/queue.html")  # past the notice of the page, the server refuses too
    expect(pending.locator("#notice")).to_contain_text("is not verified")
    shot(pending, "3-unverified")
    ok("R2: an unverified account cannot enter the queue")

    # --- Logout --------------------------------------------------------------------------
    pending.goto(BASE + "/account.html")
    pending.click("#logout")
    pending.wait_for_url("**/login.html")
    expect(pending.locator("#notice")).to_contain_text("You logged out")
    pending.goto(BASE + "/tickets.html")
    pending.wait_for_url(LOGIN_NEXT)
    ok("logout: the header offers to log in and the private pages ask for a session")
    login(pending, "nobody@ticketguard.test", "x")
    expect(pending.locator("#notice")).to_contain_text("is not correct")

    need(not errors, f"no JavaScript errors {errors or ''}")
    browser.close()
