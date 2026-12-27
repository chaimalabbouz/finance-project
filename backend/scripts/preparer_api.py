"""Prépare l'API. À relancer sans risque : ce qui est déjà fait n'est pas refait.

    python backend/scripts/preparer_api.py
"""
from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ["pyjwt>=2.10,<3", "pwdlib[argon2]>=0.3,<1", "email-validator>=2.2,<3"]


def stop(message: str) -> None:
    raise SystemExit(f"\nARRÊT : {message}")


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")


def complete_env() -> None:
    """Ajoute les réglages qui manquent à la fin de .env. Les lignes existantes ne changent pas."""
    path = ROOT / ".env"
    if not path.is_file():
        stop("je ne trouve pas le fichier .env à la racine du projet.")
    text = path.read_text(encoding="utf-8-sig")
    present = {name.upper() for name in re.findall(r"^\s*(?:export\s+)?(\w+)\s*=[ \t]*\S", text, re.MULTILINE)}
    wanted = {"API_DATABASE_USER": "rag_api", "API_DATABASE_PASSWORD": secrets.token_urlsafe(32), "JWT_SECRET": secrets.token_urlsafe(48),
              "COOKIE_SECURE": "false", "QUOTA_GUEST": "5", "QUOTA_ALL_GUESTS": "30", "QUOTA_USER": "20"}
    missing = {name: value for name, value in wanted.items() if name not in present}
    if missing:
        lines = "\n".join(f"{name}={value}" for name, value in missing.items())
        with path.open("a", encoding="utf-8") as file:
            file.write(f"{'' if text.endswith(chr(10)) or not text else chr(10)}\n# API : ne partage jamais ces valeurs\n{lines}\n")
    print(f"  OK : {len(missing)} réglage(s) ajouté(s) dans .env")


def install_packages() -> None:
    commands = [[sys.executable, "-m", "pip", "install", *PACKAGES]]
    if shutil.which("uv"):
        commands = [["uv", "add", "--active", *PACKAGES], ["uv", "pip", "install", "--python", sys.executable, *PACKAGES]]
    results = []
    for command in commands:
        results.append(run(command))
        if run([sys.executable, "-c", "import jwt, email_validator; from pwdlib.hashers import argon2"]).returncode == 0:
            print("  OK : paquets installés")
            return
    stop("les paquets ne se sont pas installés.\n" + "\n".join(result.stderr[-1500:] for result in results))


def upgrade_database() -> None:
    result = run([sys.executable, "-m", "alembic", "upgrade", "head"])
    if result.returncode:
        stop("la base n'a pas pu être mise à jour. Vérifie que Docker est démarré, puis relance.\n" + result.stderr[-2000:])
    print("  OK : tables des comptes et des discussions")


def open_api_account() -> None:
    """Donne au compte de l'API le mot de passe de .env, puis essaie de se connecter avec."""
    import psycopg
    from psycopg import sql

    from app.core.config import settings

    name, password = settings.api_database_user, settings.api_database_password.get_secret_value()
    server = {"host": settings.database_host, "port": settings.database_port, "dbname": settings.database_name, "connect_timeout": 10}
    with psycopg.connect(**server, user=settings.database_user, password=settings.database_password) as connection:
        # PostgreSQL reçoit seulement l'empreinte du mot de passe.
        hashed = connection.pgconn.encrypt_password(password.encode(), name.encode(), b"scram-sha-256").decode()
        connection.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(name), sql.Literal(hashed)))
    with psycopg.connect(**server, user=name, password=password) as connection:
        connection.execute("SELECT count(*) FROM conversations")
    print(f"  OK : l'API se connecte avec son propre compte, {name}")


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not (ROOT / "backend" / "app").is_dir():
        stop("décompresse le zip à la racine du projet, à côté du dossier backend.")
    os.chdir(ROOT)                                      # .env est lu depuis la racine
    sys.path.insert(0, str(ROOT / "backend"))
    print("Préparation de l'API...")
    complete_env()
    install_packages()
    upgrade_database()
    open_api_account()
    print("\nTERMINÉ. Démarre l'API avec :\nuvicorn app.main:app --app-dir backend --loop asyncio:SelectorEventLoop")


if __name__ == "__main__":
    main()
