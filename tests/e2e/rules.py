"""Manager and cancellation rules on the running stacks, through the edge: sales totals (UC20), prices while PAUSED
(R14), ticket cancelled from the browser (R12), event cancelled (R15) and the catalogue filters (UC01).

Run by scripts/verify_rules.sh. It creates its own event, sells three seats and cancels it at the end.
"""
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE, PASSWORD = "https://traefik", "TicketGuard2026"
expect.set_options(timeout=15_000)


def need(condition, text):
    if not condition:
        sys.exit(f"FAILED: {text}")
    print(f"OK  {text}", flush=True)


class Client:
    def __init__(self, context, who):
        self.http = context.request
        r = self.http.post(f"{BASE}/v1/auth/login", data={"email": f"{who}@ticketguard.test", "password": PASSWORD})
        body = r.json()
        self.token, self.id = body["access_token"], body["user"].get("id") or body["user"]["user_id"]

    def __call__(self, method, path, body=None, event=None, **headers):
        headers = {"Authorization": f"Bearer {self.token}"} | {k.replace("_", "-"): v for k, v in headers.items()}
        if event:
            headers["X-Event-ID"] = event
        return self.http.fetch(BASE + path, method=method, headers=headers,
                               **({"data": json.dumps(body)} if body is not None else {}))


def until(read, what, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        value = read()
        if value:
            return value
        if time.monotonic() > deadline:
            sys.exit(f"FAILED: {what} (after {seconds} s)")
        time.sleep(1)


def admitted(client, event):
    entry = until(lambda: (lambda r: r.json() if r.ok else None)(
        client("POST", f"/v1/queues/{event}/entries")), "join the queue")
    path = f"/v1/queues/{event}/entries/{entry.get('id') or entry['entry_id']}"
    return until(lambda: client("GET", path).json().get("admission_pass"), "admission")


def hold(client, event, pass_id, seats):
    body = {"event_id": event, "seats": [{"seat_id": s, "beneficiary_id": b} for s, b in seats]}

    def attempt():
        r = client("POST", "/v1/holds", body, event, Idempotency_Key=str(uuid.uuid4()), X_Admission_Pass=pass_id,
                   Content_Type="application/json")
        if r.status in (200, 201):
            return r.json()
        if r.json()["code"] not in ("admission_not_ready", "sale_not_open"):
            sys.exit(f"FAILED: hold: {r.status} {r.text()}")
        return None
    return until(attempt, "hold")


def flood(path, n):
    """n requests at once from this container's address: [(status, code)]."""
    insecure = ssl._create_unverified_context()  # self-signed certificate

    def one(_):
        try:
            with urllib.request.urlopen(BASE + path, context=insecure, timeout=20) as r:
                return r.status, None
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())["code"]
    with ThreadPoolExecutor(50) as pool:
        return list(pool.map(one, range(n)))


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(ignore_https_errors=True, locale="es-MX")
        manager, ana, bruno, carla = (Client(context, w) for w in ("manager", "ana", "bruno", "carla"))
        event = None
        try:
            venue = next(v for v in manager("GET", "/v1/venues?city=GDL").json()["items"] if v["venue_class"] == "C")
            plan = manager("GET", f"/v1/venues/{venue['id']}/plan").json()
            zone = plan["zones"][0]
            seats = [s["seat_id"] for s in zone["rows"][0]["seats"][:3]]
            now = datetime.now(UTC)
            starts = (now + timedelta(days=400 + uuid.uuid4().int % 3000)).replace(hour=20)  # 14:00 at the venue: the same date in UTC
            price = 10_000
            r = manager("POST", "/v1/manager/events", {
                "venue_id": venue["id"], "title": f"Rules check {now:%H:%M:%S}",
                "event_date": starts.date().isoformat(), "starts_at": starts.isoformat(),
                "sale_opens_at": (now + timedelta(seconds=2)).isoformat(), "queue_opens_at": now.isoformat(),
                "prices": [{"zone_id": z["zone_id"], "amount_minor": price} for z in plan["zones"]]},
                Content_Type="application/json")
            need(r.status == 201, "the manager creates an event")
            event = r.json()["id"]
            manager("POST", f"/v1/manager/events/{event}/publish")

            def sales(who=manager):
                return who("GET", f"/v1/manager/events/{event}/sales", event=event)

            day = starts.date().isoformat()
            found = ana("GET", f"/v1/events?venue_class=C&from={day}&to={day}").json()["items"]
            other = ana("GET", f"/v1/events?venue_class=A&from={day}&to={day}").json()["items"]
            need(event in [e["id"] for e in found] and event not in [e["id"] for e in other],
                 "UC01: the catalogue filters by venue class and date")

            h = hold(ana, event, admitted(ana, event), [(seats[0], ana.id), (seats[1], bruno.id)])
            r = ana("POST", f"/v1/holds/{h['id']}/checkout",
                    {"payment_method": {"type": "simulated_card", "token": "tok_ok"}}, event,
                    Idempotency_Key=str(uuid.uuid4()), Content_Type="application/json")
            need(r.status == 200, "a purchase of two seats is paid")
            Path("/out/order_id").write_text(r.json()["order_id"] + "\n", encoding="utf-8")
            t = sales().json()["totals"]
            need((t["sold"], t["revenue"]["amount_minor"]) == (2, 2 * price), "UC20: the owner sees 2 sold and what was paid")
            need(sales(ana).status == 403, "UC20: a user token gets 403")

            time.sleep(3)  # availability is grouped every second
            seatmap = context.request.get(f"{BASE}/v1/events/{event}/zones/{zone['zone_id']}/seatmap").json()
            need(sorted(seatmap["unavailable"]) == sorted(seats[:2]) and not seatmap["stale"],
                 "UC02: the public seat map shows the two sold seats, without an account")

            for step in ("pause", "resume"):
                if step == "resume":
                    manager("PATCH", f"/v1/manager/events/{event}/prices",
                            {"prices": [{"zone_id": zone["zone_id"], "amount_minor": price + 5000}]},
                            Content_Type="application/json")
                need(manager("POST", f"/v1/manager/events/{event}/{step}").ok, f"R14: {step}")
            time.sleep(2)  # outbox, broker and consumer
            h = hold(carla, event, admitted(carla, event), [(seats[2], carla.id)])
            need(h["total"]["amount_minor"] == price + 5000, "R14: a new hold pays the new price")

            page = context.new_page()
            page.goto(f"{BASE}/login.html?next=/tickets.html")
            page.fill("#email", "ana@ticketguard.test")
            page.fill("#password", PASSWORD)
            page.click("#submit")
            title = manager("GET", f"/v1/manager/events/{event}").json()["title"]
            card = page.locator(".ticket", has_text=title)
            expect(card).to_have_count(1)
            card.get_by_role("button", name="Cancel ticket").click()
            page.click("#modal-confirm")
            expect(card.get_by_text("Cancelled")).to_be_visible()
            expect(card.get_by_role("button", name="Cancel ticket")).to_have_count(0)
            page.click("[data-role=buyer]")
            expect(card).to_have_count(2)
            expect(card.get_by_role("button", name="Cancel ticket")).to_have_count(0)  # Ana paid Bruno's ticket but does not hold it
            t = sales().json()["totals"]
            need((t["sold"], t["revenue"]["amount_minor"]) == (1, price), "R12: cancelled from the browser; 1 sold left")

            r = manager("POST", f"/v1/manager/events/{event}/cancel")
            need(r.status == 202, "R15: the manager cancels the event")

            def bruno_ticket():
                items = bruno("GET", "/v1/tickets?role=holder&limit=100").json()["items"]
                return next((x for x in items if x["event_id"] == event and x["status"] == "CANCELLED"), None)
            ticket = until(bruno_ticket, "R15: the sold ticket is cancelled")
            need(ticket["cancellation_reason"] == "EVENT_CANCELLED" and ticket["refund"]["amount_minor"] == price,
                 "R15: the sold ticket is cancelled, refunding the price paid and not the new one")
            until(lambda: carla("GET", f"/v1/holds/{h['id']}", event=event).json()["status"] == "CANCELLED",
                  "R15: the hold is cancelled")
            need(sales().json()["totals"]["sold"] == 0, "R15: nothing is left sold or held")

            got = Counter(flood("/v1/cities", 1000))
            need(set(got) == {(200, None), (429, "too_many_requests")} and got[(200, None)] >= 200,
                 f"per-IP limit at the edge: {got[(200, None)]} of 1000 at once pass, the rest get 429")
            time.sleep(3)
            need(flood("/v1/cities", 1) == [(200, None)], "per-IP limit: the address is served again after a moment")
        finally:
            if event:
                manager("POST", f"/v1/manager/events/{event}/cancel")  # repeating it is harmless
            browser.close()


if __name__ == "__main__":
    main()
