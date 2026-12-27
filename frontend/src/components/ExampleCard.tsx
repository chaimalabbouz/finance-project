import { RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import { numberEvidence, parseReference } from "../lib/citations";
import { EXAMPLES, type Example } from "../lib/examples";
import { AnswerText } from "./AnswerText";
import type { EvidenceLinks } from "./Citation";
import { EvidenceBody } from "./EvidencePanel";

/** Une vraie réponse, jouée dans l'accueil. Elle n'appelle pas l'API et n'utilise aucune question du jour. */
export function ExampleCard() {
  const [index, setIndex] = useState(0);
  const [plays, setPlays] = useState(0);
  const example = EXAMPLES[index]!;
  return (
    <section className="example" aria-label="Exemple de réponse">
      <div className="example-tabs" role="group" aria-label="Choisir un exemple">
        {EXAMPLES.map((item, at) => (
          <button key={item.tab} type="button" aria-pressed={at === index} onClick={() => setIndex(at)}>
            {item.tab}
          </button>
        ))}
        <button
          type="button"
          className="icon-button"
          aria-label="Rejouer l’exemple"
          title="Rejouer l’exemple"
          onClick={() => setPlays(plays + 1)}
        >
          <RotateCcw aria-hidden="true" />
        </button>
      </div>
      <Play key={`${index} ${plays}`} example={example} />
    </section>
  );
}

function Play({ example }: { example: Example }) {
  const [shown, setShown] = useState(() => parseReference(example.first));
  const links = useMemo<EvidenceLinks>(
    () => ({ items: numberEvidence(example.answer, example.evidence), active: shown.raw, open: setShown }),
    [example, shown],
  );
  const position = links.items.findIndex((candidate) => candidate.id === shown.id);
  const item = links.items[position];
  return (
    <div className="example-play">
      <p className="example-question">{example.question}</p>
      <div className="example-answer">
        <AnswerText content={example.answer} links={links} />
      </div>
      {item && (
        <div className="example-proof">
          <div key={shown.raw}>
            <p className="example-proof-title">
              <span>{position + 1}</span>
              {item.title}
            </p>
            <EvidenceBody item={item} cell={shown.cell} links={links} reveal={false} />
            {item.document && <p className="example-document">{item.document.name}</p>}
          </div>
        </div>
      )}
      <p className="example-hint">Clique sur un numéro pour changer de preuve.</p>
    </div>
  );
}
