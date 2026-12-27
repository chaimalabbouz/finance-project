import type { Evidence, EvidenceDocument } from "../api/types";

/** Les trois exemples animés de l'accueil. Les chiffres et la phrase viennent du 10-K 2024 d'Apple. */
export interface Example {
  tab: string;
  question: string;
  answer: string;
  evidence: Evidence[];
  /** La preuve ouverte au début. */
  first: string;
}

const document = (name: string): EvidenceDocument => ({ id: null, name, url: "", position: null });
const APPLE_2024 = document("Apple, 10-K déposé le 01/11/2024");
const APPLE_2023 = document("Apple, 10-K déposé le 03/11/2023");

const revenue2024: Evidence = {
  id: "C1",
  kind: "chiffre",
  title: "Apple, chiffre d’affaires, 2024",
  company: "Apple",
  period: "2024",
  document: APPLE_2024,
  value: "391035000000",
  unit: "USD",
  display: "391,035 milliards USD",
  detail: "du 01/10/2023 au 28/09/2024",
};

const revenue2023: Evidence = {
  ...revenue2024,
  id: "C2",
  title: "Apple, chiffre d’affaires, 2023",
  period: "2023",
  document: APPLE_2023,
  value: "383285000000",
  display: "383,285 milliards USD",
  detail: "du 25/09/2022 au 30/09/2023",
};

export const EXAMPLES: Example[] = [
  {
    tab: "Une explication",
    question: "Pourquoi les services d’Apple progressent-ils en 2024 ?",
    answer:
      "Les ventes de services passent de 85,2 à **96,2 milliards USD** [T1_5_1]. Apple cite la publicité, l’App Store et le cloud [P1].",
    evidence: [
      {
        id: "T1",
        kind: "tableau",
        title: "Ventes par produit",
        company: "Apple",
        period: "2024",
        document: APPLE_2024,
        section: "Item 7",
        lines: [
          { n: 1, kind: "text", cells: ["En millions USD"] },
          { n: 2, kind: "columns", cells: ["", "2024", "2023"] },
          { n: 3, kind: "row", cells: ["iPhone", "201,183", "200,583"] },
          { n: 4, kind: "row", cells: ["Mac", "29,984", "29,357"] },
          { n: 5, kind: "row", cells: ["Services", "96,169", "85,200"] },
        ],
      },
      {
        id: "P1",
        kind: "passage",
        title: "Ce que dit Apple sur ses services",
        company: "Apple",
        period: "2024",
        document: APPLE_2024,
        section: "Item 7",
        text: "Services net sales increased during 2024 compared to 2023 due primarily to higher net sales from advertising, the App Store and cloud services.",
      },
    ],
    first: "T1_5_1",
  },
  {
    tab: "Un calcul",
    question: "De combien le chiffre d’affaires d’Apple augmente-t-il en 2024 ?",
    answer: "Il augmente de **2,0 %** [R1]. Il passe de 383,3 à 391,0 milliards USD [C2, C1].",
    evidence: [
      {
        id: "R1",
        kind: "resultat",
        title: "Évolution du chiffre d’affaires",
        company: "Apple",
        period: "2023 à 2024",
        document: null,
        value: "0.0202",
        unit: "%",
        display: "2,0 %",
        formula: "(C1 - C2) / C2",
        sources: ["C1", "C2"],
      },
      revenue2024,
      revenue2023,
    ],
    first: "R1",
  },
  {
    tab: "Un chiffre",
    question: "Quel est le chiffre d’affaires d’Apple en 2024 ?",
    answer: "Le chiffre d’affaires d’Apple est de **391,0 milliards USD** en 2024 [C1].",
    evidence: [revenue2024],
    first: "C1",
  },
];
