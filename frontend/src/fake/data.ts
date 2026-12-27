import type { AssistantMessage, Block, DocumentInfo, Evidence, EvidenceDocument, Step, TableLine } from "../api/types";

/** Les fausses réponses de la démonstration. Elles ont exactement la forme du contrat. */

export const APPLE: DocumentInfo = {
  id: "e76b0000-0000-4000-8000-000000000001",
  name: "Apple, 10-K déposé le 01/11/2024",
  company: "Apple",
  form: "10-K",
  filing_date: "2024-11-01",
  url: "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm",
  blocks: 120,
};

const inApple = (position: number | null): EvidenceDocument => ({
  id: APPLE.id,
  name: APPLE.name,
  url: APPLE.url,
  position,
});

const SERVICES_TEXT =
  "Services\n\nServices net sales increased during 2024 compared to 2023 due primarily to higher net sales from advertising, the App Store® and cloud services.";

const MARGIN_TEXT =
  "Services Gross Margin\n\nServices gross margin increased during 2024 compared to 2023 due primarily to higher Services net sales. Services gross margin percentage increased during 2024 compared to 2023 due to a different Services mix.";

const SALES_LINES: TableLine[] = [
  { n: 1, kind: "text", cells: ["Products and Services Performance"] },
  { n: 2, kind: "text", cells: ["Amounts in millions of USD"] },
  { n: 3, kind: "columns", cells: ["Year | 2024 | 2023"] },
  { n: 4, kind: "row", cells: ["iPhone", "201,183", "200,583"] },
  { n: 5, kind: "row", cells: ["Mac", "29,984", "29,357"] },
  { n: 6, kind: "row", cells: ["iPad", "26,694", "28,300"] },
  { n: 7, kind: "row", cells: ["Wearables, Home and Accessories", "37,005", "39,845"] },
  { n: 8, kind: "row", cells: ["Services", "96,169", "85,200"] },
  { n: 9, kind: "row", cells: ["Total net sales", "391,035", "383,285"] },
];

const passage: Evidence = {
  id: "P1",
  kind: "passage",
  title: "Services, explication de la hausse",
  company: "Apple",
  period: "2024",
  document: inApple(44),
  section: "Item 7",
  text: SERVICES_TEXT,
};

const table: Evidence = {
  id: "T1",
  kind: "tableau",
  title: "Ventes par produit",
  company: "Apple",
  period: "2024",
  document: inApple(42),
  section: "Item 7",
  lines: SALES_LINES,
};

const revenue2024: Evidence = {
  id: "C1",
  kind: "chiffre",
  title: "Apple, revenu, 2024",
  company: "Apple",
  period: "2024",
  document: inApple(null),
  value: "391035000000",
  unit: "USD",
  display: "391,035 milliards USD",
  detail: "du 01/10/2023 au 28/09/2024",
};

const revenue2023: Evidence = {
  id: "C2",
  kind: "chiffre",
  title: "Apple, revenu, 2023",
  company: "Apple",
  period: "2023",
  // Ce document n'est pas lisible dans le site : il reste le lien vers sec.gov.
  document: {
    id: null,
    name: "Apple, 10-K déposé le 03/11/2023",
    url: "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=0000320193&type=10-K",
    position: null,
  },
  value: "383285000000",
  unit: "USD",
  display: "383,285 milliards USD",
  detail: "du 25/09/2022 au 30/09/2023",
};

const growth: Evidence = {
  id: "R1",
  kind: "resultat",
  title: "Évolution du revenu",
  company: "Apple",
  period: "2023 à 2024",
  document: null,
  value: "0.0202",
  unit: "%",
  display: "2,0 %",
  formula: "(C1 - C2) / C2",
  sources: ["C1", "C2"],
};

const share: Evidence = {
  id: "R2",
  kind: "resultat",
  title: "Part des services dans les ventes",
  company: "Apple",
  period: "2024",
  document: null,
  value: "0.2459",
  unit: "%",
  display: "24,6 %",
  formula: "T1_8_1 / T1_9_1",
  sources: ["T1"],
};

const step = (n: number, action: Step["action"], label: string, detail: string, evidence: number, time: number): Step => ({
  n,
  action,
  label,
  detail,
  status: "ok",
  evidence_count: evidence,
  seconds: time,
});

const FIGURES = step(1, "chiffres", "Lecture des chiffres officiels", "revenu · AAPL · 2024, 2023", 2, 0.4);

export type FakeAnswer = Pick<AssistantMessage, "status" | "content" | "missing" | "evidence" | "steps">;

export interface Scenario {
  /** Le nom dans le menu de la démonstration. */
  name: string;
  question: string;
  answer: FakeAnswer;
  /** La connexion se coupe après la première étape. */
  cut?: boolean;
}

const complete: Scenario = {
  name: "Réponse complète",
  question: "Pourquoi le revenu d’Apple augmente-t-il en 2024 ?",
  answer: {
    status: "complete",
    content: [
      "Le revenu d’Apple passe de 383,3 à **391,0 milliards USD** [C1, C2], soit **+2,0 %** [R1].",
      "",
      "La hausse vient surtout des **services** :",
      "",
      "- Les services passent de 85,2 à 96,2 milliards USD [T1_8_1][T1_8_2]. Apple cite la publicité, l’App Store et le cloud [P1].",
      "- L’iPhone reste presque stable, à 201,2 milliards USD [T1_4_1].",
      "- L’iPad et les accessoires reculent [T1_6_1][T1_7_1].",
      "",
      "Les services représentent maintenant 24,6 % des ventes [R2].",
    ].join("\n"),
    missing: [],
    evidence: [revenue2024, revenue2023, growth, table, passage, share],
    steps: [
      FIGURES,
      step(2, "recherche", "Recherche dans les documents", "services net sales increase · AAPL · 2024", 1, 1.8),
      step(3, "tableau", "Recherche d’un tableau", "ventes par produit · AAPL · 2024", 1, 0.9),
      step(4, "calcul", "Calcul", "(revenu 2024 - revenu 2023) / revenu 2023", 1, 0.1),
      step(5, "calcul", "Calcul", "services 2024 / ventes totales 2024", 1, 0.1),
    ],
  },
};

const partial: Scenario = {
  name: "Réponse partielle",
  question: "Compare la marge des services d’Apple et de Microsoft en 2024",
  answer: {
    status: "partielle",
    content: "Chez Apple, la marge des services augmente en 2024. Apple l’explique par la hausse des ventes et par un autre mélange de services [P1].",
    missing: ["La marge des services de Microsoft en 2024 n’est pas dans les documents trouvés."],
    evidence: [{ ...passage, title: "Marge des services", document: inApple(47), text: MARGIN_TEXT } as Evidence],
    steps: [
      step(1, "recherche", "Recherche dans les documents", "services gross margin · AAPL, MSFT · 2024", 1, 2.1),
      { ...step(2, "tableau", "Recherche d’un tableau", "marge par segment · MSFT · 2024", 0, 5), status: "failed" },
      step(3, "verification", "Vérification des données disponibles", "MSFT · 2024", 0, 0.2),
    ],
  },
};

const notFound: Scenario = {
  name: "Rien trouvé",
  question: "Combien d’iPhone Apple a-t-il vendus en 2024 ?",
  answer: {
    status: "introuvable",
    content: "Je n’ai pas trouvé le nombre d’iPhone vendus dans les documents d’Apple.",
    missing: ["Apple publie les ventes d’iPhone en dollars, pas en nombre d’appareils."],
    evidence: [],
    steps: [
      step(1, "recherche", "Recherche dans les documents", "iPhone units sold · AAPL · 2024", 0, 1.6),
      step(2, "verification", "Vérification des données disponibles", "AAPL · 2024", 0, 0.2),
    ],
  },
};

const outside: Scenario = {
  name: "Hors des documents SEC",
  question: "Est-ce que je dois acheter des actions Apple ?",
  answer: {
    status: "hors_donnees",
    content: "Je ne peux pas te conseiller un achat. Je peux te montrer ce qu’Apple publie : ses ventes, sa marge ou ses risques.",
    missing: [],
    evidence: [],
    steps: [],
  },
};

const clarify: Scenario = {
  name: "Demande de précision",
  question: "Quel est le revenu ?",
  answer: { status: "precision", content: "De quelle entreprise et de quelle année parles-tu ?", missing: [], evidence: [], steps: [] },
};

const hello: Scenario = {
  name: "Conversation",
  question: "Bonjour !",
  answer: {
    status: "conversation",
    content: "Bonjour ! Pose-moi une question sur une entreprise. Je cherche la réponse dans ses rapports SEC et je te montre les preuves.",
    missing: [],
    evidence: [],
    steps: [],
  },
};

const breakdown: Scenario = {
  name: "Panne",
  question: "Exemple de panne",
  answer: {
    status: "panne",
    content: "Le service d’IA n’a pas répondu. Ta question n’est pas comptée.",
    missing: [],
    evidence: [],
    steps: [{ ...FIGURES, status: "failed", evidence_count: 0 }],
  },
};

const cut: Scenario = {
  name: "Connexion coupée",
  question: "Exemple de connexion coupée",
  answer: complete.answer,
  cut: true,
};

export const SCENARIOS = [complete, partial, notFound, outside, clarify, hello, breakdown, cut];

const ANOTHER: FakeAnswer = {
  status: "conversation",
  content:
    "Ceci est une démonstration : je ne cherche pas encore dans tes documents. Choisis une question dans le menu **Essayer un cas**, en haut de la page.",
  missing: [],
  evidence: [],
  steps: [],
};

export function findScenario(question: string): Pick<Scenario, "answer" | "cut"> {
  const wanted = question.trim().toLowerCase();
  return SCENARIOS.find((item) => item.question.toLowerCase() === wanted) ?? { answer: ANOTHER };
}

/** Le document de la démonstration : quelques vrais sujets, et du texte d'exemple autour. */
export function fakeBlock(position: number): Block {
  const section = position < 20 ? "Item 1" : position < 40 ? "Item 1A" : position < 80 ? "Item 7" : "Item 8";
  if (position === 42) return { position, kind: "table", section, lines: SALES_LINES };
  if (position === 44) return { position, kind: "text", section, text: SERVICES_TEXT };
  if (position === 47) return { position, kind: "text", section, text: MARGIN_TEXT };
  if (position === 50) {
    return { position, kind: "image", section, text: "Graphique : comparaison sur cinq ans du rendement total pour l’actionnaire." };
  }
  return {
    position,
    kind: "text",
    section,
    text: `Morceau d’exemple n° ${position}. Dans la vraie version, tu lis ici le texte du document, dans l’ordre du rapport déposé à la SEC.`,
  };
}
