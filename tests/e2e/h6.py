"""Hito H6 con un navegador real: registro → inicio de sesión → fila → asientos → pago → mis tickets,
renovación del token sin interrumpir, sesión vencida, R2, recuperación y cambio de contraseña, cierre de sesión.

Lo lanza scripts/verify_h6.sh, que lee del log de auth-service el enlace de recuperación cuando se le pide.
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
EVENT = demo["events"][0]  # lo publica verify_h6.sh (seeder event)
EMAIL = f"nueva-{uuid.uuid4().hex[:8]}@ticketguard.test"
PASSWORD, SEED_PASSWORD = "mi-clave-de-prueba", "TicketGuard2026"
LOGIN_NEXT = re.compile(r".*/login\.html\?next=.*")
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


def reset_link(address: str) -> str:
    """El shell busca el enlace en el log de auth-service (los correos se escriben en el log, SAD 1.2)."""
    (OUT / "mail.want").write_text(address)
    deadline = time.monotonic() + 30
    while not (OUT / "mail.txt").exists():
        if time.monotonic() > deadline:
            raise SystemExit("FALLO: nadie leyó el log de auth-service")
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
    page.reload()  # core.js lee la sesión al cargar


def expired_copy(token: str) -> str:
    """Mismo usuario con exp en el pasado. La firma no se verifica en queue ni reservation (SAD 4.5)."""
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

    def login(page: Page, address: str, password: str, *, here: bool = False) -> None:
        if not here:  # here: ya está en login.html?next=...
            page.goto(BASE + "/login.html")
        page.fill("#email", address)
        page.fill("#password", password)
        page.click("#submit")

    def shot(page: Page, name: str) -> None:
        page.screenshot(path=str(OUT / f"{name}.png"))

    join = f"#event-{EVENT['event_id']} button.primary"
    faults()

    # --- Registro y compra --------------------------------------------------------------
    page = new_page("nueva")
    page.goto(BASE + "/")
    expect(page.locator(f"#event-{EVENT['event_id']}")).to_contain_text(EVENT["city"])
    expect(page.locator("#who")).to_contain_text("Iniciar sesión")
    page.click(join)
    page.wait_for_url(LOGIN_NEXT)
    ok("sin sesión, «Hacer fila» lleva a iniciar sesión")
    page.click("text=Crear cuenta")
    page.fill("#email", EMAIL)
    page.fill("#password", PASSWORD)
    page.fill("#confirm", "otra-cosa-distinta")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("no coinciden")
    page.fill("#confirm", PASSWORD)
    shot(page, "1-registro")
    page.click("#submit")
    page.wait_for_url("**/queue.html")
    expect(page.locator("#username")).to_have_text(EMAIL.split("@")[0])
    ok("registro: entra con sesión iniciada, vuelve a la fila elegida y muestra su nombre")
    s = session(page)["auth"]
    need(s["user"]["verified"] and s["refresh"] and s["accessExp"] - time.time() * 1000 > 800_000,
         "tokens de auth-service guardados en la pestaña (access de 15 min y refresh)")

    page.wait_for_url("**/seats.html", timeout=90_000)
    ok("admitido en la fila")
    # Renovación sin interrumpir: el access token vence en 1 s y la siguiente llamada lo renueva.
    # (La consulta periódica de la pantalla o la retención, la que llegue primero, dispara la renovación.)
    with page.expect_response(lambda r: r.url.endswith("/v1/auth/refresh")) as refresh:
        with page.expect_response(
                lambda r: r.url.endswith("/v1/holds") and r.request.method == "POST") as hold:
            patch_auth(page, accessExp=int(time.time() * 1000) + 1_000)
            page.click("#Z1-R01-S01")
            page.click("#hold")
    need(refresh.value.status == 200 and hold.value.status == 201,
         "renovación antes de vencer: refresh 200 y la retención sigue (201)")
    page.wait_for_url("**/checkout.html*")
    # Un 401 inesperado (token ya vencido): la primera llamada tras recargar lo recibe, se renueva y se repite.
    statuses = []
    page.on("response", lambda r: statuses.append((r.url.split("?")[0].rsplit("/", 1)[-1], r.status))
            if "/v1/" in r.url else None)
    patch_auth(page, access=expired_copy(session(page)["auth"]["access"]),
               accessExp=int(time.time() * 1000) + 600_000)
    page.click("#pay")
    page.wait_for_url("**/order.html*")
    expect(page.locator("#paid")).to_be_visible(timeout=30_000)
    i = next((n for n, (_, code) in enumerate(statuses) if code == 401), None)
    need(i is not None and statuses[i + 1] == ("refresh", 200) and statuses[i + 2] == (statuses[i][0], 200)
         and ("checkout", 200) in statuses,
         f"401 por token vencido: se renueva, la llamada se repite y el pago termina sin que el usuario lo note {statuses}")
    shot(page, "2-pagado")
    page.click("text=Ver mis tickets")
    expect(page.locator("#list li", has_text=EVENT["name"])).to_have_count(1)
    ok("flujo completo desde el registro: el ticket aparece en «Mis tickets»")

    # --- Sesión vencida ------------------------------------------------------------------
    patch_auth(page, refresh="x" * 43, accessExp=0)
    page.wait_for_url(re.compile(r".*/login\.html\?next=%2Ftickets\.html$"))
    expect(page.locator("#notice")).to_contain_text("sesión terminó")
    ok("refresh token rechazado: vuelve a iniciar sesión y conserva la página de destino")
    login(page, EMAIL, PASSWORD, here=True)
    page.wait_for_url("**/tickets.html")
    patch_auth(page, refreshExp=int(time.time() * 1000) - 1)
    page.goto(BASE + "/account.html")
    page.wait_for_url(LOGIN_NEXT)
    ok("refresh token vencido: pantalla de inicio de sesión")

    # --- Cambio de contraseña -------------------------------------------------------------
    login(page, EMAIL, PASSWORD, here=True)
    page.wait_for_url("**/account.html")
    expect(page.locator("#email")).to_have_text(EMAIL)
    page.fill("#current", "equivocada")
    page.fill("#password", "clave-cambiada-1")
    page.fill("#confirm", "clave-cambiada-1")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("actual no es correcta")
    page.fill("#current", PASSWORD)
    page.fill("#password", "clave-cambiada-1")
    page.fill("#confirm", "clave-cambiada-1")
    page.click("#submit")
    expect(page.locator("#notice")).to_contain_text("Contraseña cambiada")
    page.goto(BASE + "/tickets.html")
    expect(page.locator("#list li")).to_have_count(1)
    ok("cambio de contraseña: la pestaña sigue con sesión")

    # --- Recuperación ---------------------------------------------------------------------
    other = new_page("recupera")
    other.goto(BASE + "/forgot.html")
    other.fill("#email", EMAIL)
    other.click("#submit")
    expect(other.locator("#sent")).to_be_visible()
    link = reset_link(EMAIL)
    need(link.startswith("https://localhost/reset.html?token="), "el enlace de recuperación está en el log")
    other.goto(link.replace("https://localhost", BASE))
    other.fill("#password", "clave-recuperada-2")
    other.fill("#confirm", "clave-recuperada-2")
    other.click("#submit")
    other.wait_for_url("**/login.html")
    expect(other.locator("#notice")).to_contain_text("Contraseña cambiada")
    login(other, EMAIL, "clave-cambiada-1")
    expect(other.locator("#notice")).to_contain_text("no son correctos")
    login(other, EMAIL, "clave-recuperada-2")
    other.wait_for_url(BASE + "/")
    other.goto(link.replace("https://localhost", BASE))
    other.fill("#password", "otra-clave-3")
    other.fill("#confirm", "otra-clave-3")
    other.click("#submit")
    expect(other.locator("#notice")).to_contain_text("venció o ya se usó")
    ok("recuperación: el enlace cambia la contraseña una sola vez y la anterior deja de valer")

    # --- R2 -------------------------------------------------------------------------------
    pending = new_page("sin verificar")
    login(pending, "sinverificar@ticketguard.test", SEED_PASSWORD)
    pending.wait_for_url(BASE + "/")
    pending.click(join)
    expect(pending.locator("#notice")).to_contain_text("no está verificada")
    shot(pending, "3-sin-verificar")
    ok("R2: una cuenta sin verificar no puede entrar a la fila")

    # --- Cierre de sesión -----------------------------------------------------------------
    pending.click("#logout")
    pending.wait_for_url("**/login.html")
    expect(pending.locator("#notice")).to_contain_text("Cerraste sesión")
    pending.goto(BASE + "/tickets.html")
    pending.wait_for_url(LOGIN_NEXT)
    ok("cerrar sesión: la cabecera ofrece entrar y las páginas privadas piden sesión")
    login(pending, "nadie@ticketguard.test", "x")
    expect(pending.locator("#notice")).to_contain_text("no son correctos")

    need(not errors, f"sin errores de JavaScript {errors or ''}")
    browser.close()
