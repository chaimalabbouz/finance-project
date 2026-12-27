# L'API : comptes et discussions

Lance les commandes depuis la racine du projet, avec Docker démarré.

| Commande | Ce qu'elle fait |
|---|---|
| `python backend/scripts/preparer_api.py` | Complète `.env`, installe 3 paquets, ajoute 5 tables et le compte `rag_api` |
| `python -m pytest tests/unit/test_api_accounts.py tests/integration/test_api_security.py` | Teste les comptes et la séparation entre utilisateurs |
| `uvicorn app.main:app --app-dir backend --loop asyncio:SelectorEventLoop` | Démarre l'API. La page http://127.0.0.1:8000/docs montre toutes les routes |

## Où est le code

- `api/auth.py`, `api/conversations.py` : les routes. `api/schemas/` : la forme des demandes et des réponses
- `api/errors.py` : la forme commune des erreurs
- `security/passwords.py` : les mots de passe, avec Argon2id
- `security/tokens.py` : le jeton JWT de 15 minutes et le cookie de 30 jours
- `security/current_user.py` : qui fait la demande, d'après le jeton
- `security/quotas.py` : les questions par jour et les essais de connexion
- `services/accounts.py`, `services/conversations.py` : le travail dans la base
- `db/api_session.py` : la connexion avec le compte limité `rag_api`
- `models/account.py`, `models/conversation.py` : les 5 tables

## Deux barrières protègent les discussions

1. Chaque requête cherche la discussion avec son identifiant et l'utilisateur du jeton.
2. PostgreSQL cache lui-même les lignes des autres au compte `rag_api` (Row Level Security).

L'API refuse de démarrer si la barrière 2 est absente, ou si `JWT_SECRET` manque.
