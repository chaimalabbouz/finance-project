# L'interface du chat

React, TypeScript et Vite. Lance les commandes depuis le dossier `frontend`.
Il faut Node.js 22.12 ou plus récent. Sous PowerShell, écris `npm.cmd` et non `npm`.

| Commande | Ce qu'elle fait |
|---|---|
| `npm.cmd ci` | Installe les paquets, une seule fois |
| `npm.cmd run demo` | Ouvre l'interface avec de fausses réponses, sans API |
| `npm.cmd run dev` | Ouvre l'interface avec la vraie API, démarrée sur le port 8000 |
| `npm.cmd test` | Lance les tests |
| `npm.cmd run build` | Prépare la version finale dans `dist` |

## Où est le code

- `src/api/` : les 12 routes du contrat, le jeton et la lecture de la réponse en direct
- `src/state/` : le compte, les discussions et la question en cours
- `src/components/` : ce qui est affiché à l'écran
- `src/lib/citations.ts` : les numéros des preuves
- `src/lib/corpus.ts` : les entreprises, le nombre de rapports et les questions proposées dans l'accueil
- `src/lib/examples.ts` : les trois exemples animés de l'accueil
- `src/styles/` : les couleurs et les tailles. Les couleurs sont en haut de `base.css`
- `src/fake/` : la fausse API de la démonstration. Elle n'est jamais dans la version finale
- `src/App.tsx` : le nom de l'application, dans `APP_NAME` (et dans `index.html` pour l'onglet)

## Trois règles

- La discussion d'un invité reste dans la mémoire de la page. Elle n'est jamais écrite dans le navigateur.
- Le jeton court reste aussi en mémoire. Le cookie de 30 jours est invisible pour le code de la page.
- Le HTML, les liens et les images écrits dans une réponse ne sont jamais affichés. Les vrais liens sont dans les preuves.
