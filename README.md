<div align="center">

<img src="docs/images/logo.svg" width="84" alt="Logo">

# FinGraph Intelligence

**L'assistant IA qui répond aux questions financières et montre la preuve de ses chiffres.**

Agentic RAG · 3 agents · 373 rapports officiels de la SEC · modèles locaux avec Ollama

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langgraph&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-000000?style=for-the-badge&logo=ollama&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-DC244C?style=for-the-badge&logo=qdrant&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)

[Démo](#-démo) · [Technologies](#-technologies) · [Extraction](#-extraction-et-prétraitement) · [Architecture](#-architecture-du-chatbot) · [Application](#-application) · [Installation](#-installation)

</div>

> [!NOTE]
> **In English:** an agentic RAG system over 373 SEC filings from 9 US companies. It extracts text, tables, XBRL data and images. Three LangGraph agents run on local models with Ollama, Python does the arithmetic, and each answer links to its evidence.

## 🎬 Démo

![Une question, les étapes en direct, puis les preuves : un tableau, un passage et un calcul](docs/images/demo.gif)

<sub>Mode démonstration, avec une réponse d'exemple. L'interface s'appelle « RAG Finance ».</sub>

## ✨ Points forts

- 📄 **Quatre types de données extraits** : textes, tableaux, chiffres officiels XBRL et **images**.
- 🤖 **Trois agents** qui se partagent le travail, avec un dossier de **skills** et un **dictionnaire financier**.
- ❓ **Il demande** l'information qui manque au lieu de deviner.
- 🛑 **Il corrige** une information fausse dans la question.
- 🔎 **Des preuves cliquables** : le passage, la case du tableau ou le calcul.
- 🧮 **Python calcule**, pas le modèle de langage.
- 🏠 **Modèles locaux** : Ollama fait tourner l'IA sur un PC sans carte graphique, sans clé API.

## 🧰 Technologies

| Rôle | Outils |
|---|---|
| **Agents** | ![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langgraph&logoColor=white) ![LangChain](https://img.shields.io/badge/LangChain-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white) |
| **Modèles d'IA** | ![Ollama](https://img.shields.io/badge/Ollama-000000?style=for-the-badge&logo=ollama&logoColor=white) ![Qwen3.5 4B](https://img.shields.io/badge/Qwen3.5_4B-615CED?style=for-the-badge) ![Qwen3 Embedding](https://img.shields.io/badge/Qwen3_Embedding-615CED?style=for-the-badge) ![Qwen2.5-VL 3B](https://img.shields.io/badge/Qwen2.5--VL_3B-615CED?style=for-the-badge) |
| **Recherche** | ![Qdrant](https://img.shields.io/badge/Qdrant-DC244C?style=for-the-badge&logo=qdrant&logoColor=white) |
| **Extraction** | ![Arelle XBRL](https://img.shields.io/badge/Arelle_XBRL-155E63?style=for-the-badge) ![Tesseract OCR](https://img.shields.io/badge/Tesseract_OCR-155E63?style=for-the-badge) |
| **Stockage** | ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white) ![MinIO](https://img.shields.io/badge/MinIO-C72E49?style=for-the-badge&logo=minio&logoColor=white) |
| **API** | ![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white) ![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white) |
| **Interface** | ![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white) ![Vite](https://img.shields.io/badge/Vite-646CFF?style=for-the-badge&logo=vite&logoColor=white) |
| **Évaluation et tests** | ![Ragas](https://img.shields.io/badge/Ragas-6E56CF?style=for-the-badge) ![pytest](https://img.shields.io/badge/pytest-0A9EDC?style=for-the-badge&logo=pytest&logoColor=white) ![Vitest](https://img.shields.io/badge/Vitest-6E9F18?style=for-the-badge&logo=vitest&logoColor=white) |
| **Environnement** | ![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white) ![uv](https://img.shields.io/badge/uv-DE5FE9?style=for-the-badge&logo=uv&logoColor=white) |

## 📥 Extraction et prétraitement

![Le chemin des données : extraction, prétraitement, puis stockage](docs/images/pipeline-donnees.png)

**Extraction.** Chaque rapport de la SEC donne quatre types de contenu :

| | Contenu | Comment |
|---|---|---|
| 📝 | **Textes** | paragraphes rattachés à leur chapitre |
| 📊 | **Tableaux** | titre, colonnes, période et unité retrouvés dans le HTML |
| 🔢 | **Chiffres XBRL** | 257 908 valeurs officielles, lues avec Arelle |
| 🖼️ | **Images** | texte lu par **Tesseract** (OCR), puis description par un **modèle de vision** (Qwen2.5-VL) |

**Prétraitement.** Les textes, les tableaux et les images sont nettoyés, découpés selon la structure du document (chunking), puis transformés en vecteurs (embedding). Chaque passage garde son entreprise, sa période et son chapitre.

> [!TIP]
> Les chiffres XBRL sont déjà des valeurs exactes. Ils vont donc directement dans PostgreSQL, sans découpage.

## 🧠 Architecture du chatbot

![L'orchestrateur, les deux agents, le savoir financier partagé et le contrôle des preuves](docs/images/architecture-chatbot.png)

### ❓ Il demande ce qui manque

> **Utilisateur :** Quelle est la marge ?

Il manque l'entreprise, le type de marge et la période. L'assistant pose **une seule question courte** pour le savoir.

### 🛑 Il corrige une information fausse

> **Utilisateur :** Pourquoi le chiffre d'affaires de Microsoft a-t-il baissé pendant l'exercice 2025 ?

En réalité, il a **augmenté de 14,9 %**, de 245,1 à 281,7 milliards de dollars. L'assistant vérifie les chiffres officiels et répond avec les vraies valeurs. Cette question fait partie des tests réussis avec Ollama.

### 📚 Il connaît la finance

| | Contenu | Exemple |
|---|---|---|
| [`skills/`](backend/app/agents/skills) | 10 fiches de méthode : rentabilité, dette, trésorerie, banques… | JPMorgan est une banque : pas de marge brute |
| [`measures.yaml`](backend/app/agents/measures.yaml) | dictionnaire de 42 mesures | « chiffre d'affaires » devient `Revenues` en XBRL |

## 💬 Application

| | 👤 Invité | 🔐 Avec un compte |
|---|---|---|
| **Accès** | sans inscription | e-mail et mot de passe |
| **Questions par jour** | 5 | 20 |
| **Discussions** | effacées à la fermeture de la page | enregistrées, à reprendre ou à renommer |

![Les discussions enregistrées à gauche, et le passage cité en jaune à droite](docs/images/compte-et-discussions.png)

Les affirmations portent un **numéro de preuve**. Un clic ouvre le passage surligné, la case du tableau ou la formule du calcul, avec un lien vers le document original.

![Les étapes de l'assistant et la formule du calcul](docs/images/etapes-et-calcul.png)

🔒 **Sécurité :** mots de passe avec Argon2id, et discussions séparées dans l'API **et** dans PostgreSQL (Row Level Security).

## 🏆 Difficultés résolues

| Difficulté | Solution |
|---|---|
| Des tableaux extraits sans titre, sans unité ou sans colonnes | Parseur corrigé, puis comparé à environ 6 500 valeurs officielles, sans erreur |
| Des graphiques que l'OCR seul ne comprend pas | Un modèle de vision après l'OCR, avec arrêt automatique en cas de panne |
| 46 608 vecteurs à calculer sans carte graphique | GPU gratuit de Kaggle : moins d'une heure |
| Des questions en français, des documents en anglais | L'agent écrit ses recherches en anglais |
| Un modèle qui peut se tromper en calculant | Une calculatrice Python qui accepte seulement des valeurs prouvées |
| L'action NVIDIA divisée par 10 | Les anciennes valeurs sont ramenées à la même base |
| Des agents à faire tourner sur un PC de 16 Go, sans carte graphique | Un modèle de 4 milliards de paramètres, compressé en 4 bits |
| Un petit modèle qui écrit parfois mal ses appels d'outils | Le code lui redemande la réponse avec un format JSON imposé |

## 📈 Résultats

Test en local avec **Ollama et `qwen3.5:4b`**, sur 14 questions :

| Questions réussies | Bons outils (F1) | Fidélité aux preuves | Contexte retrouvé | Chiffre simple |
|:---:|:---:|:---:|:---:|:---:|
| **11 / 14** | **89 %** | **88 %** | **84 %** | **66 s** |

Aucun chiffre inventé dans ces 14 réponses. Sans carte graphique, une question « pourquoi » prend environ 12 minutes.

<sub>Notes données par Ragas, avec des modèles en ligne comme juges. Pendant ce test, un service en ligne (Cohere) reclassait aussi les passages. Cette étape est facultative.</sub>

Avant le passage en local, les mêmes agents ont été testés avec des modèles en ligne : **36 questions réussies sur 42**. Le détail est dans [le rapport d'évaluation](docs/resultats-evaluation-rag.pdf).

**À améliorer :** la vitesse, la description des images (la plupart ont seulement le texte de l'OCR), les réponses aux longues questions et le repérage des informations fausses.

## 🚀 Installation

**Voir la démo**, sans clé ni base de données, avec [Node.js](https://nodejs.org) 22.12 ou plus :

```bash
git clone https://github.com/chaimalabbouz/finance-project.git
cd finance-project/frontend
npm ci
npm run demo
```

**Installer le projet complet :**

<details>
<summary><b>Voir les étapes</b> (Docker, uv, Ollama et Tesseract)</summary>

<br/>

La base n'est pas dans le dépôt : il faut télécharger les rapports et les traiter, ce qui prend plusieurs heures.

**1. Configurer et démarrer les services**

```bash
uv sync
cp .env.example .env          # puis remplir les valeurs
docker compose up -d
ollama pull qwen3.5:4b
ollama pull qwen3-embedding:0.6b
ollama pull qwen2.5vl:3b
```

Dans la console MinIO (http://127.0.0.1:9001), crée le bucket `financial-corpus` et un compte d'application avec les droits de `infra/minio/ingestion-policy.json`.

**2. Créer les tables et le compte limité de l'API**

```bash
uv run python backend/scripts/preparer_api.py
```

**3. Télécharger et traiter les rapports**

Les commandes suivantes se lancent depuis le dossier `backend`.

```bash
cd backend
uv run --env-file ../.env python -m app.ingestion.sec.seed_companies
uv run --env-file ../.env python -m app.ingestion.sec.filings_cli discover
uv run --env-file ../.env python -m app.ingestion.sec.filings_cli inventory
uv run --env-file ../.env python -m app.ingestion.sec.filings_cli download
uv run --env-file ../.env python -m app.processing.cli --all --vision-model qwen2.5vl:3b
```

**4. Découper et indexer** (long sans carte graphique ; `app/rag/kaggle_exchange.py` permet de passer par un GPU)

```bash
uv run --env-file ../.env python -c "from app.rag.config import ChunkingSettings; from app.rag.indexing import chunk_everything; from app.storage.object_storage import get_storage; chunk_everything(get_storage(), ChunkingSettings(), print)"
uv run --env-file ../.env python -c "from app.rag.config import SearchSettings; from app.rag.indexing import index_filings; index_filings(SearchSettings(), print)"
cd ..
```

**5. Démarrer l'API, puis l'interface dans un second terminal**

```bash
uv run uvicorn app.main:app --app-dir backend --loop asyncio:SelectorEventLoop
```
```bash
cd frontend
npm ci
npm run dev
```

L'interface est sur http://localhost:5173 et la documentation de l'API sur http://127.0.0.1:8000/docs.

</details>

<details>
<summary><b>Lancer les tests</b></summary>

<br/>

```bash
uv run python -m pytest tests/unit -o pythonpath=backend
cd frontend
npm ci
npm test
```

</details>

<details>
<summary><b>Voir l'organisation du code</b></summary>

<br/>

```text
backend/app/
├── ingestion/sec/       téléchargement depuis la SEC
├── processing/          extraction HTML, XBRL et images
├── rag/                 découpage, vecteurs, recherche hybride
├── agents/              graphe LangGraph, outils, calculatrice, contrôle
│   ├── prompts/         consignes des trois agents
│   └── skills/          fiches de méthode : marges, dette, banques…
├── evaluation_agents/   42 scénarios, contrôles et métriques Ragas
├── api/  services/      routes FastAPI, réponse en direct
└── security/            comptes, jetons, quotas
frontend/                interface React et TypeScript
tests/                   tests unitaires et d'intégration
```

</details>

---

<div align="center">
<sub>Projet éducatif, à partir de documents publics de la SEC. Ce n'est pas un conseil en investissement.</sub>
</div>
