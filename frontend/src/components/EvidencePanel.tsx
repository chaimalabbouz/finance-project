import { BookOpenText, ExternalLink, X } from "lucide-react";
import { Fragment, useEffect, useRef, type ReactNode } from "react";
import type { Evidence } from "../api/types";
import { REFERENCE, type Cell, type Reference } from "../lib/citations";
import { safeUrl } from "../lib/format";
import { links as routes } from "../state/route";
import { Citation, type EvidenceLinks } from "./Citation";
import { MarkedText } from "./MarkedText";
import { SourceTable } from "./SourceTable";

const KINDS: Record<Evidence["kind"], string> = {
  passage: "Passage du document",
  tableau: "Tableau du document",
  chiffre: "Chiffre officiel",
  resultat: "Calcul",
};

interface Props {
  items: Evidence[];
  shown: Reference;
  onShow: (reference: Reference) => void;
  onClose: () => void;
}

export function EvidencePanel({ items, shown, onShow, onClose }: Props) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => title.current?.focus({ preventScroll: true }), [shown.raw]);
  const index = items.findIndex((candidate) => candidate.id === shown.id);
  const item = items[index];
  if (!item) return null;
  const links: EvidenceLinks = { items, active: null, open: onShow };

  return (
    <aside
      className="panel"
      aria-label="Preuves"
      onKeyDown={(event) => {
        if (event.key === "Escape") onClose();
      }}
    >
      <header className="panel-head">
        <nav aria-label="Toutes les preuves de cette réponse">
          {items.map((other, at) => (
            <button
              key={other.id}
              type="button"
              className="panel-number"
              aria-current={other === item ? "true" : undefined}
              aria-label={`Preuve ${at + 1} : ${other.title}`}
              title={other.title}
              onClick={() => onShow({ raw: other.id, id: other.id, cell: null })}
            >
              {at + 1}
            </button>
          ))}
        </nav>
        <button type="button" className="icon-button" aria-label="Fermer les preuves" onClick={onClose}>
          <X aria-hidden="true" />
        </button>
      </header>
      <div className="panel-body" key={shown.raw}>
        <p className="panel-kind">
          {KINDS[item.kind]}
          {"section" in item && item.section && ` · ${item.section}`}
        </p>
        <h2 ref={title} tabIndex={-1}>
          {item.title}
        </h2>
        <EvidenceBody item={item} cell={shown.cell} links={links} />
        <Source item={item} cell={shown.cell} />
      </div>
    </aside>
  );
}

interface BodyProps {
  item: Evidence;
  cell: Cell | null;
  links: EvidenceLinks;
  reveal?: boolean;
}

export function EvidenceBody({ item, cell, links, reveal }: BodyProps) {
  switch (item.kind) {
    case "passage":
      return (
        <blockquote className="passage">
          <MarkedText text={item.text} />
        </blockquote>
      );
    case "tableau":
      return <SourceTable lines={item.lines} cell={cell} reveal={reveal} />;
    case "chiffre":
      return (
        <>
          <p className="figure">{item.display}</p>
          {item.detail && <p className="figure-detail">{item.detail}</p>}
          <p className="figure-detail">Valeur déclarée par l’entreprise à la SEC.</p>
        </>
      );
    case "resultat":
      return (
        <>
          <p className="figure">{item.display}</p>
          <p className="formula">
            <Formula text={item.formula} links={links} />
          </p>
          <ul className="sources">
            {item.sources.map((id) => {
              const source = links.items.find((other) => other.id === id);
              return (
                source && (
                  <li key={id}>
                    <Citation raw={id} links={links} />
                    {source.title}
                    {"display" in source && <strong>{source.display}</strong>}
                  </li>
                )
              );
            })}
          </ul>
        </>
      );
  }
}

/** « (C1 - C2) / C2 » devient « (1 − 2) / 2 », avec les mêmes numéros que dans la réponse. */
function Formula({ text, links }: { text: string; links: EvidenceLinks }) {
  const parts: ReactNode[] = [];
  let from = 0;
  for (const match of text.matchAll(REFERENCE)) {
    const known = links.items.some((item) => item.id === match[0].split("_")[0]);
    parts.push(text.slice(from, match.index), known ? <Citation raw={match[0]} links={links} /> : match[0]);
    from = match.index + match[0].length;
  }
  parts.push(text.slice(from));
  return parts.map((part, index) => (
    <Fragment key={index}>{typeof part === "string" ? part.replaceAll("*", "×").replaceAll(" - ", " − ") : part}</Fragment>
  ));
}

function Source({ item, cell }: { item: Evidence; cell: Cell | null }) {
  if (!item.document) return null;
  const { id, name, position, url } = item.document;
  const original = safeUrl(url);
  return (
    <footer className="source">
      <p>{name}</p>
      {id && (
        <a className="button primary" href={routes.document(id, position, cell)}>
          <BookOpenText aria-hidden="true" />
          Lire tout le document
        </a>
      )}
      {original && (
        <a className="button" href={original} target="_blank" rel="noopener noreferrer">
          <ExternalLink aria-hidden="true" />
          Original sur sec.gov
        </a>
      )}
    </footer>
  );
}
