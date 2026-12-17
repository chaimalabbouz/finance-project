import httpx
import pytest

from app.ingestion.sec.client import SecClient
from app.ingestion.sec.rate_limiter import RateLimiter


URL = "https://data.sec.gov/submissions/CIK0000320193.json"


class FakeClock:
    def __init__(self):
        self.current = 0.0

    def now(self):
        return self.current

    def sleep(self, seconds):
        self.current += seconds


def make_client(handler, clock, max_retries=3):
    return SecClient(
        user_agent="FinGraph Test test@example.com",
        transport=httpx.MockTransport(handler),
        clock=clock.now,
        sleep=clock.sleep,
        max_retries=max_retries,
    )


def test_success():
    clock = FakeClock()

    def handler(request):
        assert "FinGraph" in request.headers["User-Agent"]

        return httpx.Response(
            200,
            json={"name": "Apple Inc."},
        )

    with make_client(handler, clock) as client:
        data = client.get_json(URL)

    assert data["name"] == "Apple Inc."


def test_rate_limiter():
    clock = FakeClock()

    limiter = RateLimiter(
        requests_per_second=5,
        clock=clock.now,
        sleep=clock.sleep,
    )

    times = []

    for _ in range(5):
        limiter.acquire()
        times.append(clock.now())

    assert times == pytest.approx(
        [0.0, 0.2, 0.4, 0.6, 0.8]
    )


def test_retry_429():
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(clock.now())

        if len(calls) == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "6"},
            )

        return httpx.Response(200, json={"ok": True})

    with make_client(handler, clock) as client:
        assert client.get_json(URL)["ok"] is True

    assert calls == pytest.approx([0.0, 6.0])


def test_retry_503():
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(clock.now())

        if len(calls) <= 2:
            return httpx.Response(503)

        return httpx.Response(200)

    with make_client(handler, clock) as client:
        assert client.get(URL).status_code == 200

    assert calls == pytest.approx([0.0, 1.0, 3.0])


@pytest.mark.parametrize("status", [403, 404])
def test_no_retry_on_client_error(status):
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status)

    with make_client(handler, clock) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.get(URL)

    assert len(calls) == 1


def test_retry_limit():
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503)

    with make_client(
        handler, clock, max_retries=2
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.get(URL)

    assert len(calls) == 3


def test_timeout_retry():
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(request)

        if len(calls) == 1:
            raise httpx.ReadTimeout(
                "Simulated timeout",
                request=request,
            )

        return httpx.Response(200)

    with make_client(handler, clock) as client:
        assert client.get(URL).status_code == 200

    assert len(calls) == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://data.sec.gov",
        "http://127.0.0.1:5432",
        "https://data.sec.gov.evil.com",
    ],
)
def test_unauthorized_url(url):
    clock = FakeClock()

    def handler(request):
        pytest.fail("Unauthorized HTTP request was sent.")

    with make_client(handler, clock) as client:
        with pytest.raises(ValueError):
            client.get(url)


def test_external_redirect_not_followed():
    clock = FakeClock()
    calls = []

    def handler(request):
        calls.append(request)

        return httpx.Response(
            302,
            headers={"Location": "https://example.com"},
        )

    with make_client(handler, clock) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.get(URL)

    assert len(calls) == 1