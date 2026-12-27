/** Ce que l'accueil dit de la base. À changer ici quand tu ajoutes des entreprises ou des rapports. */

export const REPORT_COUNT = 374;
export const YEARS = "2022 à 2025";

export interface Company {
  name: string;
  questions: string[];
}

export const COMPANIES: Company[] = [
  {
    name: "Apple",
    questions: [
      "Pourquoi la marge nette d’Apple a-t-elle baissé en 2024 ?",
      "Compare la marge nette d’Apple et de Microsoft pour l’exercice 2025.",
      "Quelle charge d’impôt exceptionnelle Apple a-t-elle enregistrée en 2024, et pourquoi ?",
    ],
  },
  {
    name: "Microsoft",
    questions: [
      "De combien de pourcents le chiffre d’affaires de Microsoft a-t-il augmenté entre les exercices 2024 et 2025 ?",
      "La marge brute de Microsoft baisse-t-elle pendant l’exercice 2025, et pourquoi ?",
      "Calcule le free cash flow de Microsoft pour l’exercice 2025.",
    ],
  },
  {
    name: "NVIDIA",
    questions: [
      "Quel est le chiffre d’affaires de NVIDIA pour l’exercice 2025 ?",
      "De combien de pourcents le chiffre d’affaires de NVIDIA a-t-il augmenté entre les exercices 2024 et 2025 ?",
      "Calcule la marge nette de NVIDIA pour l’exercice 2025.",
    ],
  },
  {
    name: "Amazon",
    questions: [
      "Quelle part du chiffre d’affaires d’Amazon vient d’AWS en 2025, et de combien AWS a-t-il grandi ?",
      "Combien de personnes travaillent chez Amazon fin 2025 ?",
      "Comment évolue le bénéfice net d’Amazon entre 2023 et 2025 ?",
    ],
  },
  {
    name: "Alphabet",
    questions: [
      "Quel est le chiffre d’affaires d’Alphabet au troisième trimestre 2025 ?",
      "Quels risques communs Meta et Alphabet citent-elles dans leurs rapports annuels ?",
      "Comment évolue le bénéfice net d’Alphabet entre 2023 et 2025 ?",
    ],
  },
  {
    name: "Meta",
    questions: [
      "Quel est le chiffre d’affaires de Meta en 2025 ?",
      "Quels risques communs Meta et Alphabet citent-elles dans leurs rapports annuels ?",
      "Comment évolue le bénéfice net de Meta entre 2023 et 2025 ?",
    ],
  },
  {
    name: "JPMorgan",
    questions: [
      "Quel est le bénéfice net de JPMorgan au troisième trimestre 2025 ?",
      "Quel est le ratio CET1 de JPMorgan au premier trimestre 2022 ?",
      "Comment évolue le bénéfice net de JPMorgan entre 2023 et 2025 ?",
    ],
  },
  {
    name: "Walmart",
    questions: [
      "Quel est le chiffre d’affaires de Walmart au troisième trimestre 2025 ?",
      "Comment évolue le bénéfice net de Walmart entre 2023 et 2025 ?",
      "Calcule la marge nette de Walmart pour l’exercice 2025.",
    ],
  },
  {
    name: "Exxon Mobil",
    questions: [
      "Comment évolue le bénéfice net d’Exxon Mobil entre 2023 et 2025 ?",
      "Quel est le total des actifs d’Exxon Mobil fin 2025 ?",
      "Calcule la marge nette d’Exxon Mobil en 2024.",
    ],
  },
];

export const REPORTS = [
  { form: "10-K", name: "Le rapport annuel", text: "Les comptes de l’année, les risques et les explications de la direction." },
  { form: "10-Q", name: "Le rapport trimestriel", text: "Les comptes des trois derniers mois, pour suivre l’année en cours." },
  { form: "8-K", name: "L’annonce importante", text: "Des résultats, un rachat ou un changement de direction, publié en quelques jours." },
];
