import {
  BookOpenText,
  Calculator,
  ChevronDown,
  ClipboardList,
  Hash,
  ListChecks,
  Search,
  Table2,
  type LucideIcon,
} from "lucide-react";
import { useId, useState } from "react";
import type { Step, StepAction } from "../api/types";
import { plural, seconds } from "../lib/format";

const ICONS: Record<StepAction, LucideIcon> = {
  recherche: Search,
  lecture: BookOpenText,
  tableau: Table2,
  chiffres: Hash,
  verification: ListChecks,
  calcul: Calculator,
  methode: ClipboardList,
};

/** Fermé au début : la réponse passe d'abord. */
export function HowFound({ steps, duration }: { steps: Step[]; duration: number }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  if (steps.length === 0) return null;
  return (
    <div className="how-found">
      <button type="button" className="how-found-button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        Voir comment j’ai trouvé
        <span className="how-found-count">
          {plural(steps.length, "étape")}, {seconds(duration)}
        </span>
        <ChevronDown aria-hidden="true" />
      </button>
      <div id={id} hidden={!open}>
        <StepList steps={steps} />
      </div>
    </div>
  );
}

export function StepList({ steps }: { steps: Step[] }) {
  return (
    <ol className="steps">
      {steps.map((step) => {
        const Icon = ICONS[step.action] ?? Search;
        return (
          <li key={step.n} className={step.status === "failed" ? "failed" : ""}>
            <Icon aria-hidden="true" />
            <div>
              <p className="step-label">
                {step.label}
                {step.evidence_count > 0 && <span> · {plural(step.evidence_count, "preuve")}</span>}
              </p>
              {step.detail && <p className="step-detail">{step.detail}</p>}
              {step.status === "failed" && <p className="step-detail">Cette source n’a pas répondu.</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
