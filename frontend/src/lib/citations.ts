import type { Evidence } from "../api/types";

/** Une preuve désignée dans la réponse. [T1_3_2] vise la ligne 3 et le 2e montant du tableau T1. */
export interface Reference {
  raw: string;
  id: string;
  cell: Cell | null;
}

export interface Cell {
  line: number;
  column: number;
}

const ONE = String.raw`[PTCR]\d+(?:_\d+_\d+)?`;

/** « [C1] » ou « [C1, C2] ». */
export const CITATION = new RegExp(String.raw`\[(${ONE}(?:\s*[,;]\s*${ONE})*)\]`, "g");
/** « C1 » seul, dans une formule. */
export const REFERENCE = new RegExp(String.raw`\b${ONE}\b`, "g");

export function parseReference(raw: string): Reference {
  const [id = raw, line, column] = raw.split("_");
  return { raw, id, cell: line && column ? { line: Number(line), column: Number(column) } : null };
}

export function parseList(list: string): Reference[] {
  return list.split(/[,;]/).map((part) => parseReference(part.trim()));
}

/**
 * Donne un numéro simple à chaque preuve : 1 pour la première citée dans le texte, puis 2, etc.
 * Les preuves utilisées seulement par un calcul viennent après.
 */
export function numberEvidence(content: string, evidence: Evidence[]): Evidence[] {
  const byId = new Map(evidence.map((item) => [item.id, item]));
  const ordered = new Set<Evidence>();
  for (const match of content.matchAll(CITATION)) {
    for (const { id } of parseList(match[1] ?? "")) {
      const item = byId.get(id);
      if (item) ordered.add(item);
    }
  }
  for (const item of evidence) ordered.add(item);
  return [...ordered];
}

/** Le texte à copier, sans les numéros. */
export function withoutCitations(content: string): string {
  return content.replace(new RegExp(String.raw`[ \u00a0\u202f]*${CITATION.source}`, "g"), "");
}
