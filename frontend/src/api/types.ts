/** Les objets échangés avec l'API. Les noms viennent du « Contrat de l'API (étape 0) ». */

export type ErrorCode =
  | "jeton_invalide"
  | "connexion_requise"
  | "identifiants_invalides"
  | "introuvable"
  | "email_deja_utilise"
  | "question_en_cours"
  | "donnees_invalides"
  | "quota_atteint"
  | "trop_d_essais"
  | "serveur_occupe"
  | "erreur_interne";

export interface ErrorBody {
  code: ErrorCode;
  message: string;
  resets_at?: string;
  /** Le champ du formulaire en cause, pour `donnees_invalides` et `email_deja_utilise`. */
  field?: string;
}

export interface User {
  id: string;
  email: string;
  display_name: string;
}

export interface Session {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: User;
}

export interface Quota {
  limit: number;
  used: number;
  remaining: number;
  resets_at: string;
}

export interface Me {
  user: User | null;
  quota: Quota;
}

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface ConversationPage {
  items: ConversationSummary[];
  next_cursor: string | null;
}

export interface Conversation extends ConversationSummary {
  has_more: boolean;
  messages: Message[];
}

export interface UserMessage {
  id: string;
  role: "user";
  position: number | null;
  content: string;
  created_at: string;
}

export type Status =
  | "complete"
  | "partielle"
  | "introuvable"
  | "hors_donnees"
  | "precision"
  | "conversation"
  | "panne"
  | "en_cours";

export interface AssistantMessage {
  id: string;
  role: "assistant";
  position: number | null;
  status: Status;
  content: string;
  missing: string[];
  evidence: Evidence[];
  steps: Step[];
  seconds: number;
  created_at: string;
}

export type Message = UserMessage | AssistantMessage;

export type StepAction =
  | "recherche"
  | "lecture"
  | "tableau"
  | "chiffres"
  | "verification"
  | "calcul"
  | "methode";

export interface Step {
  n: number;
  action: StepAction;
  label: string;
  detail: string;
  status: "ok" | "failed";
  evidence_count: number;
  seconds: number;
}

export interface EvidenceDocument {
  id: string | null;
  name: string;
  url: string;
  position: number | null;
}

export interface TableLine {
  n: number;
  kind: "text" | "columns" | "row";
  cells: string[];
}

interface EvidenceBase {
  id: string;
  title: string;
  company: string | null;
  period: string | null;
  document: EvidenceDocument | null;
}

export type Evidence =
  | (EvidenceBase & { kind: "passage"; section: string | null; text: string })
  | (EvidenceBase & { kind: "tableau"; section: string | null; lines: TableLine[] })
  | (EvidenceBase & { kind: "chiffre"; value: string; unit: string; display: string; detail: string })
  | (EvidenceBase & {
      kind: "resultat";
      value: string;
      unit: string;
      display: string;
      formula: string;
      sources: string[];
    });

export interface DocumentInfo {
  id: string;
  name: string;
  company: string;
  form: string;
  filing_date: string;
  url: string;
  blocks: number;
}

export type Block =
  | { position: number; kind: "text" | "image"; section: string | null; text: string }
  | { position: number; kind: "table"; section: string | null; lines: TableLine[] };

export interface BlockPage {
  items: Block[];
  has_before: boolean;
  has_after: boolean;
}

export interface HistoryItem {
  role: "user" | "assistant";
  content: string;
}

/** Un invité envoie `history`. Un connecté envoie `conversation_id`. Jamais les deux. */
export type ChatRequest =
  | { question: string; history: HistoryItem[] }
  | { question: string; conversation_id: string | null };

export interface ChatStart {
  question_id: string;
  conversation: { id: string; title: string } | null;
}

export type ChatEvent =
  | { event: "start"; data: ChatStart }
  | { event: "step"; data: Step }
  | { event: "answer"; data: AssistantMessage }
  | { event: "error"; data: ErrorBody };
