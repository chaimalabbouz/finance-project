import type { AssistantMessage, HistoryItem, Message, UserMessage } from "../api/types";

/** `cut` : la connexion s'est coupée et la réponse d'un invité est perdue. */
export type ShownMessage = UserMessage | (AssistantMessage & { cut?: boolean });

export function newQuestion(content: string): UserMessage {
  return { id: crypto.randomUUID(), role: "user", position: null, content, created_at: new Date().toISOString() };
}

export function localAnswer(
  id: string,
  status: "panne" | "en_cours",
  content: string,
  cut = false,
): AssistantMessage & { cut?: boolean } {
  return {
    id,
    role: "assistant",
    position: null,
    status,
    content,
    missing: [],
    evidence: [],
    steps: [],
    seconds: 0,
    created_at: new Date().toISOString(),
    ...(cut && { cut }),
  };
}

/**
 * Range la question et sa réponse à la fin. La discussion a pu être relue pendant l'attente :
 * dans ce cas, la question et une réponse « en_cours » sont déjà là.
 */
export function settle(messages: ShownMessage[], question: UserMessage, answer: ShownMessage): ShownMessage[] {
  const index = messages.findIndex((item) => item.id === answer.id);
  if (index >= 0) return messages.map((item, at) => (at === index ? answer : item));
  return [...withoutPending(messages, question), question, answer];
}

/** Ce qui est déjà affiché avant la question en attente. */
export function withoutPending(messages: ShownMessage[], question: UserMessage): ShownMessage[] {
  const last = messages.at(-1);
  const rest = last?.role === "assistant" && last.status === "en_cours" ? messages.slice(0, -1) : messages;
  const previous = rest.at(-1);
  return previous?.role === "user" && previous.content === question.content ? rest.slice(0, -1) : rest;
}

/** Les 6 derniers messages d'un invité, sans les questions restées sans réponse. */
export function guestHistory(messages: ShownMessage[]): HistoryItem[] {
  const kept: HistoryItem[] = [];
  for (let index = 0; index < messages.length; index += 1) {
    const question = messages[index];
    const answer = messages[index + 1];
    if (question?.role !== "user" || answer?.role !== "assistant") continue;
    if (answer.status === "panne" || answer.status === "en_cours") continue;
    kept.push({ role: "user", content: question.content }, { role: "assistant", content: answer.content });
  }
  return kept.slice(-6);
}

export function isWaiting(messages: Message[]): boolean {
  const last = messages.at(-1);
  return last?.role === "assistant" && last.status === "en_cours";
}
