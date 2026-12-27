# Le chat, les preuves et les documents

À installer après les comptes (étape 1A). Lance les commandes depuis la racine du projet.

| Commande | Ce qu'elle fait |
|---|---|
| `python -m pytest tests/unit/test_api_chat.py tests/unit/test_api_documents.py` | Teste le chat sans Docker et sans LLM |
| `python -m pytest tests/integration/test_api_chat_database.py` | Teste le chat avec ta base et un faux LLM. Le test efface ce qu'il ajoute |
| `uvicorn app.main:app --app-dir backend --loop asyncio:SelectorEventLoop` | Démarre l'API |

## Où est le code

- `api/chat.py` : la route `POST /api/chat`, avec la réponse en direct
- `api/documents.py` : les deux routes pour lire un document complet
- `api/schemas/chat.py` : la forme des demandes et des réponses
- `services/chat.py` : le parcours d'une question, du quota à l'enregistrement
- `services/steps.py` : les phrases de « Voir comment j'ai trouvé »
- `services/evidence.py` : les preuves envoyées à la page
- `services/documents.py` : la lecture de la table `chunks`
- `services/memory.py` : le résumé d'une longue discussion

## À savoir

- 3 questions en même temps au maximum. Ces places sont en mémoire : lance l'API avec un seul processus.
- Le journal du serveur garde l'endroit et le type d'une erreur, jamais le texte de la question.
