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


def test_opens_with_5_failures_in_10_s(breaker):
    fail(breaker, 4)
    assert breaker.state == CLOSED
    fail(breaker, 1)
    assert breaker.state == OPEN
    with pytest.raises(BreakerOpen) as e:
        breaker.acquire()
    assert e.value.retry_after == 30


def test_failures_outside_the_window_do_not_count(breaker):
    fail(breaker, 4)
    breaker.clock.now += 10
    fail(breaker, 4)
    assert breaker.state == CLOSED


def test_a_single_probe_after_30_s(breaker):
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


def test_a_failed_probe_opens_it_again_for_30_s(breaker):
    fail(breaker, 5)
    breaker.clock.now += 30
    breaker.acquire().failure()
    assert breaker.state == OPEN
    breaker.clock.now += 29
    with pytest.raises(BreakerOpen):
        breaker.acquire()


def test_a_probe_that_never_called_leaves_the_turn_free(breaker):
    fail(breaker, 5)
    breaker.clock.now += 30
    breaker.acquire().release()
    breaker.acquire().success()
    assert breaker.state == CLOSED


def test_an_earlier_call_does_not_decide_with_the_breaker_open(breaker):
    late, later = breaker.acquire(), breaker.acquire()
    fail(breaker, 5)
    late.success()
    later.failure()
    assert breaker.state == OPEN
    breaker.clock.now += 30
    assert breaker.acquire().probe


def test_a_permit_ends_only_once(breaker):
    permit = breaker.acquire()
    for _ in range(9):
        permit.failure()
    assert breaker.state == CLOSED
