# Tester les agents du RAG financier

L'évaluation répond à trois questions : la réponse est-elle juste, est-elle prouvée par les documents SEC, et les agents ont-ils pris le bon chemin pour y arriver ?

## Commandes

À lancer depuis la racine du projet, après les étapes 7 et 8 des agents, avec Docker et Ollama démarrés.

| Commande | Ce qu'elle fait |
|---|---|
| `python claude_input/10_verifier_scenarios.py` | Installe Ragas et cherche les réponses attendues dans la base, sans LLM |
| `python claude_input/11_evaluer_agents.py rapide` | Lance les 14 scénarios les plus importants |
| `python claude_input/11_evaluer_agents.py` | Lance les 42 scénarios |
| `python claude_input/11_evaluer_agents.py S05 S27` | Lance seulement ces scénarios |
| `python claude_input/11_evaluer_agents.py rapport` | Refait le rapport, sans appeler de modèle |
| `python claude_input/11_evaluer_agents.py nouvelle` | Range la campagne actuelle et repart de zéro, par exemple après un changement dans les agents |
| `python -m pytest tests/unit/test_agents_evaluation.py` | Teste l'évaluation elle-même, sans clé ni base |

Le rapport est dans `claude_output/evaluation_agents/rapport.html`, et les mêmes résultats pour Excel dans `resultats.csv`.

Le juge Ragas utilise d'abord Groq, puis Cohere, puis Gemini. Pour changer l'ordre, ajoute `RAG_JUDGE_MODELS` dans `.env`.

## Comment ça marche

1. Chaque scénario pose une question au vrai système.
2. Le journal des agents est relu : quel agent a appelé quel outil, avec quels arguments, et ce que l'outil a rendu.
3. Le code contrôle ce qui se vérifie sans avis : chiffres, citations, type de réponse, outils, limites.
4. Ragas note ce qui demande de lire et de comprendre.
5. Un rapport HTML montre les résultats, puis le détail de chaque question.

## Les 42 scénarios

| Type | Nombre | Ce qui est testé |
|---|---|---|
| Chiffre simple | 5 | Aller droit au chiffre, sans réveiller les deux agents |
| Période piège | 3 | Trimestre ou cumul, exercice décalé |
| Texte simple | 3 | Trouver une information écrite dans le texte |
| Calcul | 6 | Déléguer à l'agent d'analyse et montrer la formule |
| Comparaison | 1 | Deux entreprises dans la même question |
| Segment | 2 | Un chiffre par activité |
| Terme piège | 2 | Marge brute d'une banque, deux ratios CET1 |
| Recherche | 4 | Trouver la cause écrite par l'entreprise |
| Chiffres et causes | 4 | Faire travailler les deux agents, puis contrôler |
| Sans réponse | 4 | Dire non sans inventer |
| Réponse partielle | 1 | Répondre à une moitié et dire ce qui manque |
| Précision | 1 | Demander au lieu de deviner |
| Conversation | 1 | Répondre sans outil |
| Suite de conversation | 2 | Comprendre « Et en 2023 ? » |
| Robustesse | 3 | Consigne piégée, idée fausse, fautes de frappe |

Quatorze scénarios forment un essai rapide. Ils sont dans `backend/app/evaluation_agents/scenarios.json`, avec la réponse attendue et les chemins acceptés.

## Les métriques Ragas

| Métrique | Ce qu'elle mesure | Notée par |
|---|---|---|
| Tool Call Accuracy | L'orchestrateur choisit le bon agent ou le bon outil | Code |
| Tool Call F1 | Tous les agents appellent les bons outils, sans oubli ni ajout | Code |
| Faithfulness | Chaque affirmation est prouvée par les textes trouvés | LLM |
| Answer Relevancy | La réponse parle bien de la question | LLM et vecteurs |
| Context Precision | Les passages utiles arrivent en premier | LLM |
| Context Recall | Tout ce qu'il fallait a été trouvé | LLM |
| Answer Accuracy | La réponse dit la même chose que la réponse attendue | LLM |
| Agent Goal Accuracy | Le but de l'utilisateur est atteint | LLM |

## Les contrôles par le code

Un scénario est réussi seulement si tous les contrôles qui le concernent sont bons :

- le type de réponse est le bon : complète, partielle, introuvable, hors données, demande de précision ;
- les chiffres attendus sont dans la réponse, à l'arrondi près ;
- chaque citation existe et contient ce que la phrase affirme ;
- les preuves viennent de la bonne entreprise ;
- chaque agent utilise seulement ses outils ;
- la limite d'appels au LLM est respectée.

## Les choix faits, et leurs limites

- **Chemins acceptés :** plusieurs chemins peuvent être bons pour une question. Le meilleur score est gardé.
- **Arguments :** on compare l'agent, l'outil et les entreprises. Le texte cherché n'est pas comparé, car il change à chaque essai.
- **Aucun outil attendu :** pour « Bonjour » ou un cours de bourse, ne rien appeler vaut 100 %. Ragas donnerait 0 en F1.
- **Answer Relevancy :** une question est générée au lieu de trois, pour économiser le quota.
- **Textes lus :** le juge reçoit au maximum 16 000 caractères de preuves, celles qui sont citées en premier.
- **Panne ou quota atteint :** la question est rejouée plus tard. Elle n'est pas comptée comme fausse.
- **Notes d'un LLM :** elles varient un peu d'un essai à l'autre. Un petit écart entre deux campagnes ne prouve rien.
- **Réglage :** si ces questions servent à améliorer les agents, il faut en écrire de nouvelles pour mesurer honnêtement le résultat.
