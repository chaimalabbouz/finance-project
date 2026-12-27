import { SCENARIOS } from "../fake/data";
import { useApp } from "../state/app";

/** Visible seulement dans la démonstration : les réponses sont des exemples écrits à l'avance. */
export function DemoBar() {
  const { ask, pending, openState } = useApp();
  return (
    <div className="demo-bar">
      <span>Démonstration : les réponses sont des exemples.</span>
      <label>
        Essayer un cas
        <select
          value=""
          disabled={pending !== null || openState !== "idle"}
          onChange={(event) => void ask(event.target.value)}
        >
          <option value="" disabled>
            Choisir…
          </option>
          {SCENARIOS.map((item) => (
            <option key={item.name} value={item.question}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}
