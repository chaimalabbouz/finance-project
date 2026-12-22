# FinGraph — patch traitement parallèle + coupe-circuit Groq

Ce ZIP contient des fichiers de remplacement pour le projet FinGraph existant.
Il ne contient pas le projet complet et ne modifie aucune donnée PostgreSQL ou MinIO.

## Modifications incluses

- `cli.py` : traitement de 2 filings en parallèle par défaut (`--workers 2`), réglable de 1 à 4.
- `images.py` : un contrôleur Groq partagé par tous les workers ; appels VLM sérialisés ; `max_retries=0` dans le SDK ; arrêt du VLM après 3 erreurs consécutives. Une réussite remet le compteur à zéro. Les erreurs d'authentification/facturation ou les erreurs HTTP définitives (400, 401, 402, 403, 404, 422) ouvrent immédiatement le circuit.
- `pipeline.py` : Groq n'est plus recréé par filing ; OCR continue même si le circuit Groq est ouvert ; les analyses VLM manquantes sont marquées `skipped_circuit_open` et ne sont pas mises en cache ; une erreur VLM seule devient un avertissement advisory et ne fait pas échouer l'extraction textuelle/XBRL.
- `pipeline.py` : verrou par clé de cache pour éviter deux analyses identiques simultanées ; validation Arelle sérialisée par sécurité pendant que le reste des filings tourne en parallèle.
- `object_storage.py` : pool urllib3 dimensionné pour les workers afin d'éviter les avertissements de pool MinIO saturé.
- `tests/unit/test_groq_circuit_breaker.py` : tests du coupe-circuit, du reset après succès et de la sérialisation des appels Groq.

## Installation PowerShell

À exécuter depuis la racine du projet `C:\Users\LENOVO\Desktop\rag_finance`.

```powershell
$zip = "$HOME\Downloads\FinGraph_Parallel_Groq_v1.zip"
$backup = ".backups\parallel-groq-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Force -Path $backup | Out-Null

Copy-Item backend\app\processing\cli.py "$backup\cli.py"
Copy-Item backend\app\processing\pipeline.py "$backup\pipeline.py"
Copy-Item backend\app\processing\images.py "$backup\images.py"
Copy-Item backend\app\storage\object_storage.py "$backup\object_storage.py"

Expand-Archive -LiteralPath $zip -DestinationPath . -Force
Write-Host "Sauvegarde créée dans : $backup"
```

Si le ZIP n'est pas dans `Downloads`, modifier uniquement la valeur de `$zip`.

## Tests — dans cet ordre

### 1. Vérifier la syntaxe

```powershell
uv run python -m py_compile backend\app\processing\cli.py backend\app\processing\pipeline.py backend\app\processing\images.py backend\app\storage\object_storage.py
```

Aucune sortie signifie que la compilation Python a réussi.

### 2. Vérifier les tests unitaires

```powershell
uv run pytest tests\unit\test_groq_circuit_breaker.py tests\unit\test_xbrl_accuracy.py tests\unit\test_processing_contracts.py tests\unit\test_processing_performance.py -q
```

Attendu : tous les tests passent. Ne pas lancer le batch complet si un test échoue.

### 3. Vérifier les options CLI

```powershell
uv run python -m app.processing.cli --help
```

Vérifier la présence de `--workers` et `--groq-min-interval`.

### 4. Test d'intégration local PostgreSQL + MinIO

```powershell
$env:RUN_PROCESSING_LIVE = "1"
$env:PROCESSING_TEST_ACCESSION = "0000320193-25-000079"
uv run pytest tests\integration\test_processing_live.py -v
Remove-Item Env:RUN_PROCESSING_LIVE
Remove-Item Env:PROCESSING_TEST_ACCESSION
```

Ce test existant utilise `--no-ocr` et vérifie le traitement/réemploi d'un filing Apple ; il ne consomme pas de quota Groq.

### 5. Test réel d'un filing avec Groq

D'abord, choisir un accession non encore traité avec cette requête :

```powershell
docker compose exec postgres psql -U fingraph -d fingraph -c "SELECT f.accession_number, c.ticker, f.form_type, f.filing_date FROM filings f JOIN companies c ON c.id = f.company_id WHERE NOT EXISTS (SELECT 1 FROM processing_runs p WHERE p.filing_id = f.id) ORDER BY f.filing_date DESC LIMIT 10;"
```

Puis remplacer `ACCESSION_A_TESTER` par un résultat :

```powershell
uv run --env-file .env python -m app.processing.cli --accession ACCESSION_A_TESTER --vision-model groq:qwen/qwen3.8-27b --fast --workers 2
```

Vérifier dans les logs : `workers=2`, les appels Groq `200 OK` s'il y a des images sélectionnées, puis le statut du filing. Si trois erreurs consécutives surviennent, le contrôleur Groq s'ouvre ; les appels VLM suivants sont ignorés, mais OCR/HTML/XBRL/tables continuent.

### 6. Test de parallélisme sur un petit lot

```powershell
uv run --env-file .env python -m app.processing.cli --ticker AMZN --limit 5 --vision-model groq:qwen/qwen3.8-27b --fast --workers 2
```

Observer que deux lignes `Starting filing_id=...` peuvent apparaître avant que l'un des filings termine. Les filings déjà complets peuvent être réutilisés, c'est normal.

### 7. Lancement complet — seulement après validation des étapes précédentes

```powershell
uv run --env-file .env python -m app.processing.cli --all --vision-model groq:qwen/qwen3.8-27b --fast --workers 2 --retry-review
```

`--retry-review` relance les runs `review_required`; les runs `complete` restent réutilisés. Le traitement complet peut continuer même si le coupe-circuit Groq s'ouvre.

## Vérification après le batch

```powershell
docker compose exec postgres psql -U fingraph -d fingraph -c "SELECT status, COUNT(*) FROM processing_runs GROUP BY status ORDER BY status;"
```

Pour examiner le statut Groq enregistré dans le rapport d'un filing, consulter `processing_runs.details->'vision_controller'`.

## Retour arrière

Utiliser le dossier de sauvegarde affiché lors de l'installation :

```powershell
Copy-Item "$backup\cli.py" backend\app\processing\cli.py -Force
Copy-Item "$backup\pipeline.py" backend\app\processing\pipeline.py -Force
Copy-Item "$backup\images.py" backend\app\processing\images.py -Force
Copy-Item "$backup\object_storage.py" backend\app\storage\object_storage.py -Force
```

## Limites connues

- Le parallélisme porte sur les filings : 2 pipelines locales travaillent simultanément. Les appels Groq sont volontairement sérialisés et espacés pour ne pas envoyer de rafales depuis les workers.
- Le maximum CLI est limité à 4 workers. Commencer à 2 sur la machine actuelle (16 Go RAM) ; ne monter à 3 qu'après mesure de la RAM et du CPU.
- Ce patch a été vérifié par compilation Python et tests isolés du coupe-circuit dans l'environnement de préparation. Il doit encore passer les tests de ton environnement, car PostgreSQL, MinIO, Arelle, les dépendances et les fichiers de ton dépôt ne sont pas tous présents dans le ZIP.
