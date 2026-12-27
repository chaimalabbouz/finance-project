import { useApp } from "../state/app";

const EXAMPLES = [
  "Pourquoi le revenu d’Apple augmente-t-il en 2024 ?",
  "Compare la marge des services d’Apple et de Microsoft en 2024",
  "Combien d’iPhone Apple a-t-il vendus en 2024 ?",
];

export function Welcome() {
  const { ask, pending, quota } = useApp();
  return (
    <div className="welcome">
      <h1>
        Une question, une réponse, <mark>la preuve</mark>.
      </h1>
      <p>
        Je cherche dans les rapports 10-K, 10-Q et 8-K. Chaque chiffre porte un numéro : clique dessus pour voir le passage ou le
        tableau.
      </p>
      <ul>
        {EXAMPLES.map((text) => (
          <li key={text}>
            <button type="button" disabled={pending !== null || quota?.remaining === 0} onClick={() => void ask(text)}>
              {text}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
