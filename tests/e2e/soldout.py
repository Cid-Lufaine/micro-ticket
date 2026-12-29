"""The last ticket is sold (IMP-53): whoever waits in the queue, whoever is choosing seats and whoever arrives later see
the page of the end of the sale, which closes by itself after one minute. If a ticket is cancelled, the queue opens again.

Run by scripts/verify_sold_out.sh. It creates an event with a single seat on sale and cancels it at the end.
"""
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect, sync_playwright
from rules import BASE, PASSWORD, Client, admitted, hold, need, until

expect.set_options(timeout=20_000)


def enter(browser, who, event):
    """A person with their own browser, sent to the queue of the event by the button of the shop."""
    page = browser.new_context(ignore_https_errors=True, locale="es-MX").new_page()
    page.goto(f"{BASE}/login.html")
    page.fill("#email", f"{who}@ticketguard.test")
    page.fill("#password", PASSWORD)
    page.click("#submit")
    page.wait_for_url(f"{BASE}/")
    page.goto(f"{BASE}/#/event/{event}")
    page.get_by_role("button", name="Join the queue").first.click()
    return page


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True)
        manager, ana = Client(context, "manager"), Client(context, "ana")
        event = None
        try:
            venue = next(v for v in manager("GET", "/v1/venues?city=GDL").json()["items"] if v["venue_class"] == "C")
            plan = manager("GET", f"/v1/venues/{venue['id']}/plan").json()
            seats = [s["seat_id"] for z in plan["zones"] for r in z["rows"] for s in r["seats"]]
            now = datetime.now(UTC)
            for _ in range(5):  # 409: another event already has that venue and day (R13)
                starts = (now + timedelta(days=400 + uuid.uuid4().int % 3000)).replace(hour=20)
                r = manager("POST", "/v1/manager/events", {
                    "venue_id": venue["id"], "title": f"Sold-out check {now:%H:%M:%S}",
                    "event_date": starts.date().isoformat(), "starts_at": starts.isoformat(),
                    "sale_opens_at": (now + timedelta(seconds=1)).isoformat(), "queue_opens_at": now.isoformat(),
                    "prices": [{"zone_id": z["zone_id"], "amount_minor": 10_000} for z in plan["zones"]],
                    "blocked_seats": seats[1:]}, Content_Type="application/json")
                if r.status != 409:
                    break
            need(r.status == 201, "an event with one seat on sale")
            event = r.json()["id"]
            manager("POST", f"/v1/manager/events/{event}/publish")
            h = hold(ana, event, admitted(ana, event), [(seats[0], ana.id)])

            choosing = enter(browser, "bruno", event)
            choosing.wait_for_url("**/seats.html")
            need(manager("POST", f"/v1/manager/events/{event}/pause").ok, "the sale is paused, so the next person waits")
            time.sleep(2)  # outbox, broker and consumer
            # The shop does not offer the queue while PAUSED: the button is not used here.
            waiting = browser.new_context(ignore_https_errors=True, locale="es-MX").new_page()
            waiting.goto(f"{BASE}/login.html")
            waiting.evaluate("id => sessionStorage.setItem('ticketguard', JSON.stringify({eventId: id}))", event)
            waiting.goto(f"{BASE}/login.html?next=/queue.html")
            waiting.fill("#email", "carla@ticketguard.test")
            waiting.fill("#password", PASSWORD)
            waiting.click("#submit")
            expect(waiting.locator("#position")).to_have_text("1")
            time.sleep(3)
            need(waiting.url.endswith("/queue.html") and choosing.url.endswith("/seats.html"),
                 "the last seat is held but not paid: nobody is sent away")

            r = ana("POST", f"/v1/holds/{h['id']}/checkout",
                    {"payment_method": {"type": "simulated_card", "token": "tok_ok"}}, event,
                    Idempotency_Key=str(uuid.uuid4()), Content_Type="application/json")
            need(r.status == 200, "Ana pays the last ticket")
            paid = time.monotonic()
            waiting.wait_for_url("**/sold-out.html", timeout=20_000)
            shown = time.monotonic()
            need(True, f"whoever waited sees the end of the sale {shown - paid:.0f} s later")
            expect(waiting.locator("#timer")).to_have_text(re.compile(r"^(01:00|00:5\d)$"))
            waiting.screenshot(path="/out/sold-out.png")
            choosing.wait_for_url("**/sold-out.html", timeout=20_000)
            need(True, "whoever was choosing seats sees it too")
            need(manager("POST", f"/v1/manager/events/{event}/resume").ok, "the sale resumes")
            time.sleep(2)
            r = ana("POST", f"/v1/queues/{event}/entries")
            late = Client(context, "diego")("POST", f"/v1/queues/{event}/entries")
            need((r.json()["code"], late.json()["code"]) == ("already_has_ticket", "sold_out"),
                 "nobody else can join, and the buyer is told about their ticket")
            shop = browser.new_context(ignore_https_errors=True).new_page()
            shop.goto(f"{BASE}/#/event/{event}")
            expect(shop.locator(".pill.state", has_text="Sold out")).to_be_visible()
            expect(shop.get_by_role("button", name="Join the queue")).to_have_count(0)
            need(True, "the shop shows it as sold out, without the button")

            waiting.wait_for_url(f"{BASE}/", timeout=70_000)
            closed = time.monotonic() - shown
            need(55 <= closed <= 66, f"the page closes by itself after {closed:.0f} s")

            ticket = next(t for t in ana("GET", "/v1/tickets?role=holder&limit=100").json()["items"]
                          if t["event_id"] == event)
            r = ana("POST", f"/v1/tickets/{ticket.get('ticket_id') or ticket['id']}/cancel", event=event)
            need(r.status == 200, "Ana cancels the ticket")
            until(lambda: Client(context, "diego")("POST", f"/v1/queues/{event}/entries").ok, "the queue opens again")
            need(True, "the seat goes back on sale and the queue opens again")
        finally:
            if event:
                manager("POST", f"/v1/manager/events/{event}/cancel")
            browser.close()


if __name__ == "__main__":
    main()
