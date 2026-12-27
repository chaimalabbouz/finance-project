"""Les mots de passe, hachés avec Argon2id. Le calcul est lent exprès : il tourne dans un fil séparé."""
from __future__ import annotations

import asyncio
from functools import lru_cache

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()        # Argon2id, 64 Mio et 3 passages : au-dessus du minimum de l'OWASP


@lru_cache
def _decoy() -> str:
    return _hasher.hash("aucun compte ne porte ce mot de passe")


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password: str, stored: str | None) -> bool:
    """Sans compte, le calcul est fait quand même : le temps de réponse ne dit pas si l'e-mail existe."""
    def check() -> bool:
        return _hasher.verify(password, stored or _decoy()) and stored is not None

    return await asyncio.to_thread(check)
