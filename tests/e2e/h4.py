"""Hito H4 con un navegador real (Chromium): https://traefik → api-gateway → event gateway.

Lo lanza scripts/verify_h4.sh, que detiene y arranca reservation-service cuando este guion lo pide
(archivos en /out). El navegador solo alcanza Traefik; psp-sim se usa para decidir el resultado del pago.
"""
import json
import re
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

BASE, OUT = "https://traefik", Path("/out")
demo = json.loads(Path("/demo/demo.json").read_text(encoding="utf-8"))
EVENT = demo["events"][0]  # el que acaba de publicar verify_h4.sh (seeder event)
EMAIL = {p["name"]: p["email"] for p in demo["profiles"]}
PASSWORD = "TicketGuard2026"  # cuentas del seeder
expect.set_options(timeout=15_000)


def ok(text: str) -> None:
    print(f"OK  {text}", flush=True)


def need(condition, text: str) -> None:
    if not condition:
        raise SystemExit(f"FALLO: {text}")
    ok(text)


def faults(**values) -> None:
    base = {"mode": "normal", "approval_rate": 1, "delay_min_ms": 100, "delay_max_ms": 500}
    urllib.request.urlopen(urllib.request.Request(
        "http://psp-sim:8000/psp/admin/faults", json.dumps(base | values).encode(),
        {"Content-Type": "application/json"}), timeout=5).read()


def ask(step: str) -> None:
    """Pide al guion de shell que detenga o arranque reservation y espera a que lo haga."""
    (OUT / f"{step}.want").touch()
    deadline = time.monotonic() + 120
    while not (OUT / f"{step}.done").exists():
        if time.monotonic() > deadline:
            raise SystemExit(f"FALLO: nadie atendió «{step}»")
        time.sleep(0.2)


with sync_playwright() as p:
    browser = p.chromium.launch()
    errors: list[str] = []

    def new_page(name: str, **options) -> Page:
        context = browser.new_context(ignore_https_errors=True, locale="es-MX",
                                      **{"viewport": {"width": 1280, "height": 900}, **options})
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(f"{name}: {e}"))
        page.on("dialog", lambda d: d.accept())
        return page

    def enter(name: str, join: bool = True, **options) -> Page:
        """Inicia sesión con la cuenta del seeder y entra a la fila del evento (o a mis tickets)."""
        page = new_page(name, **options)
        page.goto(BASE + "/login.html")
        page.fill("#email", EMAIL[name])
        page.fill("#password", PASSWORD)
        page.click("#submit")
        page.wait_for_url(BASE + "/")
        if join:
            page.click(f"#event-{EVENT['event_id']} button.primary")
        else:
            page.click("header >> text=Mis tickets")
        return page

    def admitted(page: Page) -> None:
        page.wait_for_url("**/seats.html", timeout=90_000)

    def pick(page: Page, *seats: str) -> None:
        for s in seats:
            page.click(f"#{s}")

    def hold(page: Page, *seats: str) -> None:
        pick(page, *seats)
        page.click("#hold")
        page.wait_for_url("**/checkout.html*")

    def shot(page: Page, name: str) -> None:
        page.screenshot(path=str(OUT / f"{name}.png"))

    # --- Espera -----------------------------------------------------------------------
    faults()
    ana = enter("Ana")
    expect(ana.locator("#position")).to_have_text("1")
    bruno = enter("Bruno")
    expect(bruno.locator("#position")).to_have_text("2")
    bruno.reload()
    expect(bruno.locator("#position")).to_have_text("2")
    polls: list[float] = []
    ana.on("request", lambda r: polls.append(time.monotonic()) if "/entries/" in r.url else None)
    shot(ana, "1-espera")
    unverified = enter("Samuel (sin verificar)")
    expect(unverified.locator("#notice")).to_contain_text("no está verificada")
    ana.wait_for_timeout(9_000)
    gaps = [round(b - a, 1) for a, b in zip(polls, polls[1:])]
    need(gaps and all(1.8 <= g <= 4 for g in gaps),
         f"espera: posición conservada al refrescar y consultas cada poll_after (2 s): {gaps}")
    full = enter("Luis", join=False)
    full.route("**/entries", lambda r: r.fulfill(
        status=503, headers={"Content-Type": "application/problem+json", "Retry-After": "120"},
        body=json.dumps({"code": "queue_full", "status": 503, "title": "Queue is full"})))
    full.goto(BASE + "/")
    full.click(f"#event-{EVENT['event_id']} button.primary")
    full.wait_for_url("**/queue-full.html")
    ok("queue_full (respuesta simulada en el navegador) redirige a queue-full.html")

    # --- Asientos ---------------------------------------------------------------------
    admitted(ana)
    admitted(bruno)
    ok("admitidos al abrir la venta")
    pick(ana, "Z1-R03-S10", "Z1-R03-S11", "Z1-R03-S13")
    expect(ana.locator("#notice")).to_contain_text("contiguos")
    expect(ana.locator("#count")).to_have_text("1/6")
    pick(ana, "Z1-R03-S12", "Z1-R03-S11", "Z1-R03-S10", "Z1-R03-S09", "Z1-R03-S08", "Z1-R03-S07")
    expect(ana.locator("#count")).to_have_text("6/6")
    expect(ana.locator("#notice")).to_contain_text("como máximo 6")
    pick(ana, "Z1-R03-S10")
    expect(ana.locator("#notice")).to_contain_text("extremos")
    pick(ana, "Z1-R03-S13", "Z1-R03-S12", "Z1-R03-S11", "Z1-R03-S10")
    expect(ana.locator("#count")).to_have_text("2/6")
    people = ana.locator("#list select")
    names = people.nth(1).locator("option").all_text_contents()
    need(len(names) == 7 and "Gabriela" not in names,
         "la lista de personas solo tiene al comprador y a sus amigos")
    people.nth(0).select_option("")
    expect(ana.locator("#hold")).to_be_disabled()
    people.nth(1).select_option("")
    people.nth(0).select_option(label="Ana (tú)")
    people.nth(1).select_option(label="Bruno")
    shot(ana, "2-asientos")
    with ana.expect_response(
            lambda r: r.url.endswith("/v1/holds") and r.request.method == "POST") as info:
        ana.click("#hold")
    need(info.value.status == 201 and info.value.headers.get("x-served-by"),
         "retención 201 por Traefik → api-gateway → event gateway")
    ana.wait_for_url("**/checkout.html*")
    pick(bruno, "Z1-R03-S09")
    bruno.locator("#list select").nth(0).select_option(label="Carla")
    bruno.click("#hold")
    expect(bruno.locator("#notice")).to_contain_text("ya no está libre")
    expect(bruno.locator("#Z1-R03-S09")).to_be_disabled()
    ok("asiento ajeno: 409 y el mapa lo marca no libre")

    # --- Pago -------------------------------------------------------------------------
    first = ana.locator("#timer").inner_text()
    ana.wait_for_timeout(2_000)
    second = ana.locator("#timer").inner_text()
    need(re.fullmatch(r"\d\d:\d\d", first) and second < first,
         f"cuenta regresiva de la retención: {first} → {second}")
    ana.reload()
    expect(ana.locator("#list tr")).to_have_count(2)
    ana.goto(BASE + "/seats.html")
    ana.wait_for_url("**/checkout.html*")
    expect(ana.locator("#pay")).to_be_visible()
    ok("refrescar o volver al mapa recupera la retención activa")
    shot(ana, "3-pago")
    faults(approval_rate=0)
    ana.click("#pay")
    ana.wait_for_url("**/seats.html")
    expect(ana.locator("#notice")).to_contain_text("Te quedan 2 intentos")
    ok("pago rechazado: vuelve al mapa con 2 intentos")
    faults(delay_min_ms=8000, delay_max_ms=8000)
    hold(ana, "Z1-R05-S01", "Z1-R05-S02")
    ana.click("#pay")
    expect(ana.locator("#pending")).to_be_visible()
    expect(ana.locator("#paid")).to_be_hidden()
    shot(ana, "4-incierta")
    expect(ana.locator("#paid")).to_be_visible(timeout=60_000)
    ok("orden incierta: se consulta y solo al quedar PAID se muestra el éxito")
    faults()
    ana.click("text=Ver mis tickets")
    here = EVENT["name"]
    expect(ana.locator("#list li", has_text=here)).to_have_count(1)
    ana.click("text=Los que pagué")
    expect(ana.locator("#list li", has_text=here)).to_have_count(2)
    shot(ana, "5-tickets")
    need(ana.locator("#list li", has_text=here).count() == 2, "mis tickets: 2 pagados en este evento")
    friend = enter("Bruno", join=False)
    expect(friend.locator("#list li", has_text=here)).to_have_count(1)
    ok("mis tickets: el amigo ve el suyo")

    # --- Tercer intento ---------------------------------------------------------------
    gabriela = enter("Gabriela")
    admitted(gabriela)
    for left in (2, 1, 0):
        hold(gabriela, "Z1-R10-S05")
        gabriela.click("#cancel")
        gabriela.wait_for_url("**/seats.html" if left else "**/queue.html")
    expect(gabriela.locator("#reason")).to_contain_text("3 intentos", timeout=20_000)
    gabriela.click("#again")
    admitted(gabriela)
    ok("tres cancelaciones terminan el turno; al volver a la fila obtiene otro pase")

    # --- S4 ---------------------------------------------------------------------------
    hugo, irene = enter("Hugo"), enter("Irene")
    admitted(hugo)
    admitted(irene)
    hold(irene, "Z1-R12-S01")
    expect(irene.locator("#pay")).to_be_visible()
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
             f"S4: POST …{path} con reservation detenido → 503 service_unavailable con "
             f"Retry-After: 10 en {seconds * 1000:.0f} ms")
        expect(page.locator("#notice")).to_contain_text("no está disponible")
        expect(page.locator("#notice")).to_contain_text("Reintento disponible")
    shot(hugo, "6-s4")
    ask("start")
    for page in (hugo, irene):
        page.locator("#notice button").click(timeout=20_000)
    hugo.wait_for_url("**/checkout.html*")
    irene.wait_for_url("**/order.html*")
    expect(irene.locator("#paid")).to_be_visible(timeout=30_000)
    ok("al volver reservation, «Reintentar» completa la retención y el pago")

    phone = enter("Javier", viewport={"width": 390, "height": 800})
    admitted(phone)
    need(phone.evaluate("document.documentElement.scrollWidth <= innerWidth"),
         "móvil: sin desbordamiento horizontal")
    shot(phone, "7-movil")
    need(not errors, f"sin errores de JavaScript {errors or ''}")

    grafana = browser.new_context(locale="es-MX",
                                  viewport={"width": 1500, "height": 1250}).new_page()
    grafana.goto("http://grafana:3000/d/apertura?kiosk")
    expect(grafana.get_by_text("p95 por ruta")).to_be_visible(timeout=40_000)
    grafana.wait_for_timeout(6_000)
    shot(grafana, "8-grafana")
    need(grafana.get_by_text("No data").count() == 0,
         "panel «Apertura de venta» con datos en todos sus cuadros")
    browser.close()
