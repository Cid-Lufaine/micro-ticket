import pytest
from app.breaker import CLOSED, HALF_OPEN, OPEN, Breaker, BreakerOpen


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def breaker():
    b = Breaker(5, 10, 30, Clock())
    return b


def fail(b, n):
    for _ in range(n):
        b.acquire().failure()


def test_abre_con_5_fallos_en_10_s(breaker):
    fail(breaker, 4)
    assert breaker.state == CLOSED
    fail(breaker, 1)
    assert breaker.state == OPEN
    with pytest.raises(BreakerOpen) as e:
        breaker.acquire()
    assert e.value.retry_after == 30


def test_los_fallos_fuera_de_la_ventana_no_cuentan(breaker):
    fail(breaker, 4)
    breaker.clock.now += 10
    fail(breaker, 4)
    assert breaker.state == CLOSED


def test_una_sola_sonda_a_los_30_s(breaker):
    fail(breaker, 5)
    breaker.clock.now += 29.9
    with pytest.raises(BreakerOpen):
        breaker.acquire()
    breaker.clock.now += 0.1
    probe = breaker.acquire()
    assert breaker.state == HALF_OPEN
    with pytest.raises(BreakerOpen):
        breaker.acquire()
    probe.success()
    assert breaker.state == CLOSED
    fail(breaker, 4)
    assert breaker.state == CLOSED


def test_la_sonda_fallida_reabre_otros_30_s(breaker):
    fail(breaker, 5)
    breaker.clock.now += 30
    breaker.acquire().failure()
    assert breaker.state == OPEN
    breaker.clock.now += 29
    with pytest.raises(BreakerOpen):
        breaker.acquire()


def test_una_sonda_que_no_llego_a_llamar_deja_el_turno_libre(breaker):
    fail(breaker, 5)
    breaker.clock.now += 30
    breaker.acquire().release()
    breaker.acquire().success()
    assert breaker.state == CLOSED


def test_una_llamada_anterior_no_decide_con_el_breaker_abierto(breaker):
    late, later = breaker.acquire(), breaker.acquire()
    fail(breaker, 5)
    late.success()
    later.failure()
    assert breaker.state == OPEN
    breaker.clock.now += 30
    assert breaker.acquire().probe


def test_un_permiso_termina_una_sola_vez(breaker):
    permit = breaker.acquire()
    for _ in range(9):
        permit.failure()
    assert breaker.state == CLOSED
