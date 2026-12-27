import { Check, Copy, FileSearch, RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import type { AssistantMessage } from "../api/types";
import { numberEvidence, withoutCitations, type Reference } from "../lib/citations";
import { plural } from "../lib/format";
import { AnswerText } from "./AnswerText";
import type { EvidenceLinks } from "./Citation";
import { HowFound } from "./Steps";

interface Props {
  message: AssistantMessage & { cut?: boolean };
  /** La preuve ouverte dans le panneau, si elle vient de cette réponse. */
  active: string | null;
  onOpen: (message: AssistantMessage, reference: Reference) => void;
  /** Absent quand une question est déjà en cours, ou pour une ancienne réponse. */
  onRetry: (() => void) | null;
}

export function Answer({ message, active, onOpen, onRetry }: Props) {
  const links = useMemo<EvidenceLinks>(
    () => ({
      items: numberEvidence(message.content, message.evidence),
      active,
      open: (reference) => onOpen(message, reference),
    }),
    [message, active, onOpen],
  );

  if (message.status === "en_cours") {
    return (
      <div className="answer" role="status">
        <Working text="La réponse n’est pas finie. Elle s’affichera ici dès qu’elle est prête…" />
      </div>
    );
  }
  if (message.status === "panne") {
    return (
      <div className="answer">
        <div className="breakdown">
          <h3>{message.cut ? "Connexion coupée" : "Problème technique"}</h3>
          <p>{message.content}</p>
          {onRetry && (
            <button type="button" className="button" onClick={onRetry}>
              <RotateCcw aria-hidden="true" />
              {message.cut ? "Reposer la question" : "Réessayer"}
            </button>
          )}
        </div>
        <HowFound steps={message.steps} duration={message.seconds} />
      </div>
    );
  }

  const first = links.items[0];
  return (
    <div className="answer">
      <HowFound steps={message.steps} duration={message.seconds} />
      {message.status === "hors_donnees" && <p className="tag">Hors des documents SEC</p>}
      <AnswerText content={message.content} links={links} />
      {message.missing.length > 0 && (
        <div className="missing">
          <h3>Ce qui manque</h3>
          <ul>
            {message.missing.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      )}
      <div className="answer-tools">
        {first && (
          <button type="button" className="tool" onClick={() => links.open({ raw: first.id, id: first.id, cell: null })}>
            <FileSearch aria-hidden="true" />
            {plural(links.items.length, "preuve")}
          </button>
        )}
        <CopyButton text={withoutCitations(message.content)} />
      </div>
    </div>
  );
}

export function Working({ text }: { text: string }) {
  return (
    <p className="working">
      <span className="working-mark" aria-hidden="true" />
      {text}
    </p>
  );
}

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<"ready" | "done" | "failed">("ready");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("done");
    } catch {
      setState("failed");
    }
    setTimeout(() => setState("ready"), 2000);
  };
  return (
    <button type="button" className="tool" onClick={() => void copy()}>
      {state === "done" ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      <span role="status">{{ ready: "Copier", done: "Copié", failed: "Copie impossible" }[state]}</span>
    </button>
  );
}
