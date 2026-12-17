import logging
import os
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Self

import httpx
from dotenv import load_dotenv

from app.ingestion.sec.rate_limiter import RateLimiter


logger = logging.getLogger(__name__)

ALLOWED_HOSTS = frozenset({
    "www.sec.gov",
    "data.sec.gov",
})

RETRYABLE_STATUS_CODES = frozenset({
    429, 500, 502, 503, 504,
})


class SecResponseError(Exception):
    """Raised when SEC returns an invalid response."""


class SecClient:
    def __init__(
        self,
        user_agent: str,
        requests_per_second: float = 5.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not user_agent.strip() or "@" not in user_agent:
            raise ValueError(
                "SEC User-Agent must contain contact information."
            )

        if not 0 <= max_retries <= 5:
            raise ValueError("Invalid retry configuration.")

        self.max_retries = max_retries
        self._sleep = sleep

        self.rate_limiter = RateLimiter(
            requests_per_second=requests_per_second,
            clock=clock,
            sleep=sleep,
        )

        self._client = httpx.Client(
            headers={
                "User-Agent": user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "*/*",
            },
            timeout=httpx.Timeout(
                connect=10.0,
                read=30.0,
                write=10.0,
                pool=5.0,
            ),
            limits=httpx.Limits(
                max_connections=5,
                max_keepalive_connections=2,
            ),
            verify=True,
            follow_redirects=False,
            transport=transport,
        )

    @staticmethod
    def _validate_url(url: str) -> httpx.URL:
        target = httpx.URL(url)

        if (
            target.scheme != "https"
            or target.host not in ALLOWED_HOSTS
            or target.port not in (None, 443)
            or target.username
            or target.password
            or target.fragment
        ):
            raise ValueError(
                "URL is not an authorized SEC endpoint."
            )

        return target

    @staticmethod
    def _retry_after(response: httpx.Response) -> float:
        value = response.headers.get("Retry-After")

        if not value:
            return 0.0

        try:
            return max(0.0, float(int(value)))
        except (ValueError, OverflowError):
            pass

        try:
            retry_date = parsedate_to_datetime(value)

            if retry_date.tzinfo is None:
                retry_date = retry_date.replace(
                    tzinfo=timezone.utc
                )

            delay = (
                retry_date - datetime.now(timezone.utc)
            ).total_seconds()

            return max(0.0, delay)

        except (ValueError, TypeError, OverflowError):
            return 0.0

    def get(self, url: str) -> httpx.Response:
        target = self._validate_url(url)

        for attempt in range(self.max_retries + 1):
            self.rate_limiter.acquire()

            try:
                response = self._client.get(target)

            except (
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ) as exc:
                if attempt == self.max_retries:
                    raise

                delay = min(2 ** attempt, 30)

                logger.warning(
                    "SEC network error: %s. Retry in %ss.",
                    type(exc).__name__,
                    delay,
                )

                self._sleep(delay)
                continue

            if response.is_success:
                logger.debug(
                    "SEC request successful: %s",
                    target,
                )
                return response

            if (
                response.status_code
                not in RETRYABLE_STATUS_CODES
                or attempt == self.max_retries
            ):
                response.raise_for_status()

            base = 5 if response.status_code == 429 else 1

            delay = max(
                min(base * 2 ** attempt, 30),
                self._retry_after(response),
            )

            # Do not retry prematurely if SEC asks
            # us to wait longer than our retry budget.
            if delay > 60:
                response.raise_for_status()

            logger.warning(
                "SEC HTTP %s. Retry %s/%s in %ss.",
                response.status_code,
                attempt + 1,
                self.max_retries,
                delay,
            )

            response.close()
            self._sleep(delay)

        raise RuntimeError("Unexpected retry state.")

    def get_json(self, url: str) -> dict[str, Any]:
        response = self.get(url)

        try:
            data = response.json()
        except ValueError as exc:
            raise SecResponseError(
                "SEC returned invalid JSON."
            ) from exc

        if not isinstance(data, dict):
            raise SecResponseError(
                "Expected a JSON object."
            )

        return data

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def get_sec_client() -> SecClient:
    load_dotenv()

    return SecClient(
        user_agent=os.environ["SEC_USER_AGENT"],
        requests_per_second=float(
            os.getenv("SEC_REQUESTS_PER_SECOND", "5")
        ),
        max_retries=int(
            os.getenv("SEC_MAX_RETRIES", "3")
        ),
    )