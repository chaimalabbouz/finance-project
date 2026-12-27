import type { Evidence } from "../api/types";
import { parseReference, type Reference } from "../lib/citations";

export interface EvidenceLinks {
  /** Les preuves dans l'ordre de leurs numéros : la première porte le numéro 1. */
  items: Evidence[];
  active: string | null;
  open: (reference: Reference) => void;
}

/** Le petit numéro cliquable dans une phrase ou dans une formule. */
export function Citation({ raw, links }: { raw: string; links: EvidenceLinks }) {
  const reference = parseReference(raw);
  const index = links.items.findIndex((item) => item.id === reference.id);
  const item = links.items[index];
  // Une preuve absente ne doit pas avoir l'air vérifiable.
  if (!item) return null;
  return (
    <button
      type="button"
      className="citation"
      aria-pressed={links.active === raw}
      aria-label={`Preuve ${index + 1} : ${item.title}`}
      title={item.title}
      onClick={() => links.open(reference)}
    >
      {index + 1}
    </button>
  );
}
