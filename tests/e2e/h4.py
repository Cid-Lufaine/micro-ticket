"""Milestone H4 with a real browser (Chromium): https://traefik → api-gateway → event gateway.

Started by scripts/verify_h4.sh, which stops and starts reservation-service when this script asks for it
(files in /out). The browser only reaches Traefik; psp-sim is used to decide the result of the payment.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE, OUT = "https://traefik", Path("/out")
demo = json.loads(Path("/demo/demo.json").read_text(encoding="utf-8"))
EVENT = demo["events"][0]  # the one just published by verify_h4.sh (seeder event)
EMAIL = {p["name"]: p["email"] for p in demo["profiles"]}
PASSWORD = "TicketGuard2026"  # accounts of the seeder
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


def ask(step: str) -> None:
    """Asks the shell script to stop or start reservation and waits for it."""
    (OUT / f"{step}.want").touch()
    deadline = time.monotonic() + 120
    while not (OUT / f"{step}.done").exists():
        if time.monotonic() > deadline:
            raise SystemExit(f"FAILED: nobody handled \"{step}\"")
        time.sleep(0.2)


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors: list[str] = []

    def new_page(name: str, **options) -> Page:
        context = browser.new_context(ignore_https_errors=True, locale="es-MX",
                                      **{"viewport": {"width": 1280, "height": 900}, **options})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(f"{name}: {e}"))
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

    def enter(name: str, join: bool = True, **options) -> Page:
        """Logs in with the seeder's account and enters the queue of the event (or my tickets)."""
        page = new_page(name, **options)
        page.goto(BASE + "/login.html")
        page.fill("#email", EMAIL[name])
        page.fill("#password", PASSWORD)
        page.click("#submit")
        page.wait_for_url(BASE + "/")
        if join:
            find_event(page)
            page.click(f"#event-{EVENT['event_id']} button.primary")
        else:
            page.click("header >> text=My tickets")
        return page

    def admitted(page: Page) -> None:
        page.wait_for_url("**/seats.html", timeout=90_000)

    def pick(page: Page, *seats: str) -> None:
        zone = page.locator("#zones button").nth(int(seats[0][1]) - 1)  # Z1, Z2: the seats come with their zone
        if zone.get_attribute("aria-pressed") != "true":
            zone.click()
        for s in seats:
            page.click(f"#{s}")

    def hold(page: Page, *seats: str, friend: str | None = None) -> None:
        pick(page, *seats)
        if friend:  # only the buyer is assigned by itself
            page.locator("#list select").nth(1).select_option(label=friend)
        page.click("#hold")
        page.wait_for_url("**/checkout.html*")

    def shot(page: Page, name: str) -> None:
        page.screenshot(path=str(OUT / f"{name}.png"))

    def identity(name: str, method: str) -> None:
        """Does (PUT) or undoes (DELETE) the simulated check of an account (IMP-59)."""
        api = browser.new_context(ignore_https_errors=True).request
        token = api.post(f"{BASE}/v1/auth/login", data={"email": EMAIL[name], "password": PASSWORD}).json()["access_token"]
        r = api.fetch(f"{BASE}/v1/auth/identity-verification", method=method, headers={"Authorization": f"Bearer {token}"})
        need(r.ok, f"{name}: simulated check {'done' if method == 'PUT' else 'undone'}")

    # --- Waiting ----------------------------------------------------------------------
    faults()
    identity("Fabián", "DELETE")
    ana = enter("Ana")
    expect(ana.locator("#position")).to_have_text("1")
    bruno = enter("Bruno")
    expect(bruno.locator("#position")).to_have_text("2")
    bruno.reload()
    expect(bruno.locator("#position")).to_have_text("2")
    polls: list[float] = []
    ana.on("request", lambda r: polls.append(time.monotonic()) if "/entries/" in r.url else None)
    shot(ana, "1-waiting")
    unverified = enter("Samuel (unverified)")
    expect(unverified.locator("#tg-verify-gate-backdrop")).to_contain_text("Blocked by server")
    unverified.goto(BASE + "/queue.html")  # past the notice of the page, the server refuses too (R2)
    expect(unverified.locator("#notice")).to_contain_text("is not verified")
    ana.wait_for_timeout(9_000)
    gaps = [round(b - a, 1) for a, b in zip(polls, polls[1:])]
    need(gaps and all(1.8 <= g <= 4 for g in gaps),
         f"waiting: position kept on refresh and one poll every poll_after (2 s): {gaps}")
    full = enter("Luis", join=False)
    full.route("**/entries", lambda r: r.fulfill(
        status=503, headers={"Content-Type": "application/problem+json", "Retry-After": "120"},
        body=json.dumps({"code": "queue_full", "status": 503, "title": "Queue is full"})))
    full.goto(BASE + "/")
    find_event(full)
    full.click(f"#event-{EVENT['event_id']} button.primary")
    full.wait_for_url("**/queue-full.html")
    ok("queue_full (answer simulated in the browser) redirects to queue-full.html")

    # --- Seats ------------------------------------------------------------------------
    admitted(ana)
    admitted(bruno)
    ok("admitted when the sale opens")
    pick(ana, "Z1-R03-S10", "Z1-R03-S11", "Z1-R03-S13")
    expect(ana.locator("#notice")).to_contain_text("must be adjacent")
    expect(ana.locator("#count")).to_have_text("1/6")
    pick(ana, "Z1-R03-S12", "Z1-R03-S11", "Z1-R03-S10", "Z1-R03-S09", "Z1-R03-S08", "Z1-R03-S07")
    expect(ana.locator("#count")).to_have_text("6/6")
    expect(ana.locator("#notice")).to_contain_text("at most 6")
    pick(ana, "Z1-R03-S10")
    expect(ana.locator("#notice")).to_contain_text("from the ends")
    pick(ana, "Z1-R03-S13", "Z1-R03-S12", "Z1-R03-S11", "Z1-R03-S10")
    expect(ana.locator("#count")).to_have_text("2/6")
    people = ana.locator("#list select")
    names = people.nth(1).locator("option").all_text_contents()
    need(names[1:] == ["Ana (you)", "Bruno", "Carla", "Diego", "Elena"],
         "the list of people only has the buyer and their verified friends: not Gabriela, nor Fabián (IMP-59)")
    menu = people.nth(1).element_handle()
    menu.focus()
    for _ in range(2):  # the map asks again who can receive a ticket
        ana.wait_for_event("response", lambda r: "/v1/beneficiaries/" in r.url)
    ana.wait_for_timeout(300)
    need(menu.evaluate("m => m.isConnected && m === document.activeElement"),
         "an open menu of people stays open while the map refreshes")
    identity("Fabián", "PUT")
    expect(people.nth(1).locator("option", has_text="Fabián")).to_have_count(1)
    ok("a friend who verifies their account appears in the list (IMP-59)")
    people.nth(0).select_option("")
    expect(ana.locator("#hold")).to_be_disabled()
    people.nth(1).select_option("")
    people.nth(0).select_option(label="Ana (you)")
    people.nth(1).select_option(label="Bruno")
    expect(ana.locator("#list li").first).to_contain_text("row C, seat")  # rows are letters
    shot(ana, "2-seats")
    # Bruno opens the zone before the hold and stops hearing about it: only an old map lets him try the same seat.
    pick(bruno, "Z1-R03-S09")
    bruno.route("**/v1/seat-map/**", lambda r: r.abort())
    with ana.expect_response(
            lambda r: r.url.endswith("/v1/holds") and r.request.method == "POST") as info:
        ana.click("#hold")
    need(info.value.status == 201 and info.value.headers.get("x-served-by"),
         "hold 201 through Traefik → api-gateway → event gateway")
    ana.wait_for_url("**/checkout.html*")
    bruno.click("#toggle-dock")  # the bar stays closed when nobody is left to choose
    bruno.locator("#list select").nth(0).select_option(label="Diego")
    bruno.click("#hold")
    expect(bruno.locator("#notice")).to_contain_text("no longer free")
    expect(bruno.locator("#Z1-R03-S09")).to_be_disabled()
    ok("someone else's seat: 409 and the map marks it not free")
    bruno.unroute("**/v1/seat-map/**")

    # --- Payment ----------------------------------------------------------------------
    first = ana.locator("#timer").inner_text()
    ana.wait_for_timeout(2_000)
    second = ana.locator("#timer").inner_text()
    need(re.fullmatch(r"\d\d:\d\d", first) and second < first,
         f"countdown of the hold: {first} → {second}")
    ana.reload()
    expect(ana.locator("#list tr")).to_have_count(2)
    ana.goto(BASE + "/seats.html")
    ana.wait_for_url("**/checkout.html*")
    expect(ana.locator("#pay")).to_be_visible()
    ok("refreshing or going back to the map recovers the active hold")
    def fill_card(page: Page) -> None:
        page.fill("#card-name", "Ana Buyer")
        page.fill("#card-number", "4532123456789012")
        page.select_option("#card-exp-month", "12")
        page.select_option("#card-exp-year", index=2)
        page.fill("#card-cvv", "123")

    shot(ana, "3-payment")
    faults(approval_rate=0)
    fill_card(ana)
    ana.click("#pay")
    ana.wait_for_url("**/seats.html")
    expect(ana.locator("#notice")).to_contain_text("You have 2 attempts left")
    ok("payment declined: back to the map with 2 attempts")
    faults(delay_min_ms=8000, delay_max_ms=8000)
    hold(ana, "Z1-R05-S01", "Z1-R05-S02", friend="Bruno")
    fill_card(ana)
    ana.click("#pay")
    expect(ana.locator("#pending")).to_be_visible()
    expect(ana.locator("#paid")).to_be_hidden()
    shot(ana, "4-uncertain")
    expect(ana.locator("#paid")).to_be_visible(timeout=60_000)
    ok("uncertain order: it is polled and success is shown only once it is PAID")
    faults()
    ana.click("text=See my tickets")
    here = EVENT["name"]
    expect(ana.locator("#list li", has_text=here)).to_have_count(1)
    ana.click("text=Paid by me")
    expect(ana.locator("#list li", has_text=here)).to_have_count(2)
    shot(ana, "5-tickets")
    need(ana.locator("#list li", has_text=here).count() == 2, "my tickets: 2 paid in this event")
    friend = enter("Bruno", join=False)
    expect(friend.locator("#list li", has_text=here)).to_have_count(1)
    ok("my tickets: the friend sees theirs")

    # --- Third attempt ---------------------------------------------------------------
    gabriela = enter("Gabriela")
    admitted(gabriela)
    for left in (2, 1, 0):
        hold(gabriela, "Z1-R10-S05")
        gabriela.click("#cancel")
        gabriela.click("#modal-confirm")
        gabriela.wait_for_url("**/seats.html" if left else "**/queue.html")
    expect(gabriela.locator("#reason")).to_contain_text("the 3 attempts", timeout=20_000)
    gabriela.click("#again")
    admitted(gabriela)
    ok("three cancellations end the turn; back in the queue they get another pass")

    # --- S4 ---------------------------------------------------------------------------
    hugo, irene = enter("Hugo"), enter("Irene")
    admitted(hugo)
    admitted(irene)
    hold(irene, "Z1-R12-S01")
    expect(irene.locator("#pay")).to_be_visible()
    fill_card(irene)
    pick(hugo, "Z1-R11-S01")
    ask("stop")
    for page, button, path in ((hugo, "#hold", "/v1/holds"), (irene, "#pay", "/checkout")):
        with page.expect_response(lambda r, path=path: r.url.endswith(path)) as info:
            start = time.monotonic()
            page.click(button)
        seconds, r = time.monotonic() - start, info.value
        body = r.json()
        need(r.status == 503 and r.headers["content-type"] == "application/problem+json"
             and r.headers["retry-after"] == "10" and body["code"] == "service_unavailable"
             and body["request_id"] == r.request.headers["x-request-id"] and seconds < 1,
             f"S4: POST …{path} with reservation stopped → 503 service_unavailable with "
             f"Retry-After: 10 in {seconds * 1000:.0f} ms")
        expect(page.locator("#notice")).to_contain_text("is not available")
        expect(page.locator("#notice")).to_contain_text("Retry available")
    shot(hugo, "6-s4")
    ask("start")
    for page in (hugo, irene):
        page.locator("#notice button").click(timeout=20_000)
    hugo.wait_for_url("**/checkout.html*")
    irene.wait_for_url("**/order.html*")
    expect(irene.locator("#paid")).to_be_visible(timeout=30_000)
    ok("when reservation is back, \"Retry\" completes the hold and the payment")

    phone = enter("Javier", viewport={"width": 390, "height": 800})
    admitted(phone)
    need(phone.evaluate("document.documentElement.scrollWidth <= innerWidth"),
         "mobile: no horizontal overflow")
    shot(phone, "7-phone")
    need(not errors, f"no JavaScript errors {errors or ''}")

    grafana = browser.new_context(locale="es-MX",
                                  viewport={"width": 1500, "height": 1250}).new_page()
    grafana.goto("http://grafana:3000/d/opening?kiosk")
    expect(grafana.get_by_text("p95 by route")).to_be_visible(timeout=40_000)
    grafana.wait_for_timeout(6_000)
    shot(grafana, "8-grafana")
    need(grafana.get_by_text("No data").count() == 0,
         "dashboard \"Sale opening\" with data in every panel")
    browser.close()
