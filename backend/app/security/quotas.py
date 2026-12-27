"""Les limites : questions par jour (dans la base) et essais de connexion (en mémoire, car l'API est un seul processus)."""
from __future__ import annotations

import hashlib
import hmac
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from ipaddress import ip_address, ip_network

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.api.errors import ApiError
from app.core.config import settings
from app.db.api_session import transaction
from app.models.account import DailyUsage
from app.security.current_user import User
from app.security.tokens import secret

ALL_GUESTS = "invites"


def client_ip(request: Request) -> str:
    """Une box IPv6 reçoit des milliards d'adresses : on garde la partie commune (/64)."""
    host = request.client.host if request.client else "inconnue"
    try:
        address = ip_address(host)
    except ValueError:
        return host
    if address.version == 6:
        return str(address.ipv4_mapped or ip_network((address.packed[:8] + bytes(8), 64)))
    return str(address)


# --- questions par jour --------------------------------------------------------------------


@dataclass(frozen=True)
class Quota:
    limit: int
    used: int
    remaining: int
    resets_at: datetime


def today() -> date:
    return datetime.now(UTC).date()


def next_reset() -> datetime:
    return datetime.combine(today() + timedelta(days=1), time(), UTC)


def counters(user: User | None, ip: str, day: date) -> list[tuple[str, int, str]]:
    """Les compteurs à vérifier : nom, limite, message. L'adresse d'un invité n'est jamais écrite dans la base."""
    if user:
        return [(f"user:{user.id}", settings.quota_user, f"Tu as utilisé tes {settings.quota_user} questions du jour.")]
    mark = hmac.new(secret(), f"invite|{day}|{ip}".encode(), hashlib.sha256).hexdigest()
    return [
        (f"invite:{mark}", settings.quota_guest, f"Tu as utilisé tes {settings.quota_guest} questions du jour. Crée un compte pour continuer."),
        (ALL_GUESTS, settings.quota_all_guests, "Les invités ont utilisé toutes les questions du jour. Crée un compte pour continuer."),
    ]


async def take(user: User | None, ip: str) -> None:
    """Compte une question, ou lève quota_atteint sans rien compter."""
    day = today()
    async with transaction() as session:
        for subject, limit, message in counters(user, ip, day):
            add = insert(DailyUsage).values(subject=subject, day=day, questions=1)
            add = add.on_conflict_do_update(index_elements=["subject", "day"], set_={"questions": DailyUsage.questions + 1},
                                            where=DailyUsage.questions < limit).returning(DailyUsage.questions)
            if limit < 1 or await session.scalar(add) is None:
                raise ApiError(429, "quota_atteint", message, next_reset())


async def give_back(user: User | None, ip: str) -> None:
    """Rend la question après une panne."""
    day = today()
    async with transaction() as session:
        for subject, _, _ in counters(user, ip, day):
            await session.execute(update(DailyUsage).where(DailyUsage.subject == subject, DailyUsage.day == day)
                                  .values(questions=func.greatest(DailyUsage.questions - 1, 0)))


async def read(user: User | None, ip: str) -> Quota:
    day = today()
    limits = counters(user, ip, day)
    async with transaction() as session:
        rows = await session.execute(select(DailyUsage.subject, DailyUsage.questions)
                                     .where(DailyUsage.day == day, DailyUsage.subject.in_([subject for subject, _, _ in limits])))
        used = {row.subject: row.questions for row in rows}
    subject, limit, _ = limits[0]
    remaining = min(max(maximum - used.get(name, 0), 0) for name, maximum, _ in limits)
    return Quota(limit, used.get(subject, 0), remaining, next_reset())


# --- essais de connexion -------------------------------------------------------------------


class Attempts:
    """Au plus `limit` essais par adresse pendant `window`."""

    def __init__(self, limit: int, window: timedelta, message: str) -> None:
        self.limit, self.window, self.message = limit, window, message
        self._times: defaultdict[str, list[datetime]] = defaultdict(list)

    def add(self, ip: str) -> datetime:
        now = datetime.now(UTC)
        for key in [key for key, times in self._times.items() if times[-1] <= now - self.window]:
            del self._times[key]
        times = [moment for moment in self._times.get(ip, []) if moment > now - self.window]
        if len(times) >= self.limit:
            raise ApiError(429, "trop_d_essais", self.message, times[0] + self.window)
        self._times[ip] = [*times, now]
        return now

    def remove(self, ip: str, attempt: datetime) -> None:
        """L'essai a réussi : il ne compte pas."""
        if attempt in self._times.get(ip, []):
            self._times[ip].remove(attempt)
            if not self._times[ip]:
                del self._times[ip]


login_failures = Attempts(5, timedelta(minutes=15), "Trop d'essais de connexion. Attends quelques minutes.")
registrations = Attempts(5, timedelta(hours=1), "Trop de comptes créés. Réessaie dans une heure.")
