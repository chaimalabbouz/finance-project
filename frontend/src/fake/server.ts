import type {
  AssistantMessage,
  ChatRequest,
  Conversation,
  ErrorCode,
  Message,
  Quota,
  Session,
  Step,
  User,
} from "../api/types";
import { APPLE, fakeBlock, findScenario, SCENARIOS } from "./data";

/**
 * Une fausse API, dans la page. Elle remplace seulement `fetch` : le reste de l'interface
 * est le même code qu'avec la vraie API. Elle n'est pas dans la version finale.
 */

interface StoredConversation {
  id: string;
  userId: string;
  title: string;
  updated_at: string;
  messages: Message[];
}

interface Store {
  users: User[];
  /** Joue le rôle du cookie. */
  loggedIn: string | null;
  conversations: StoredConversation[];
  used: Record<string, number>;
}

/** Où la démonstration garde les comptes connectés. Rien d'un invité n'y va, et aucun mot de passe. */
export interface Storage {
  read(): string | null;
  write(text: string): void;
}

const LIMITS = { guest: 5, user: 20 };

export class FakeServer {
  private readonly store: Store;
  private guestUsed = 0;
  private busy = new Set<string>();

  constructor(
    private readonly storage: Storage,
    /** 1 pour la démonstration, 0 pour les tests. */
    private readonly speed = 1,
  ) {
    const saved = storage.read();
    this.store = saved ? (JSON.parse(saved) as Store) : { users: [], loggedIn: null, conversations: [], used: {} };
  }

  readonly fetch = async (url: string, init: RequestInit = {}): Promise<Response> => {
    await this.wait(120);
    const { pathname, searchParams } = new URL(url, "http://demo.local");
    const method = init.method ?? "GET";
    const body = init.body ? JSON.parse(String(init.body)) : {};
    const token = new Headers(init.headers).get("Authorization")?.replace("Bearer ", "") ?? null;
    const user = token ? (this.store.users.find((item) => `demo.${item.id}` === token) ?? null) : null;
    if (token && !user) return fail(401, "jeton_invalide", "Ta connexion a expiré.");

    const [, , area, id, sub] = pathname.split("/");
    if (area === "auth") return this.auth(id ?? "", body);
    if (area === "me") return json(200, { user, quota: this.quota(user) });
    if (area === "conversations") return this.conversations(user, method, id, body, searchParams);
    if (area === "documents") return this.documents(id ?? "", sub, searchParams);
    if (area === "chat") return this.chat(user, body as ChatRequest);
    return fail(404, "introuvable", "Cette page n’existe pas.");
  };

  private auth(action: string, body: { email?: string; password?: string; display_name?: string }): Response {
    const { store } = this;
    const email = (body.email ?? "").trim().toLowerCase();
    if (action === "logout") {
      store.loggedIn = null;
      this.save();
      return new Response(null, { status: 204 });
    }
    if (action === "refresh") {
      const user = store.users.find((item) => item.id === store.loggedIn);
      return user ? json(200, session(user)) : fail(401, "connexion_requise", "Connecte-toi pour continuer.");
    }
    const known = store.users.find((item) => item.email === email);
    if (action === "login") {
      // La démonstration ne garde pas les mots de passe : elle accepte tout mot de passe assez long.
      if (!known || (body.password ?? "").length < 12) {
        return fail(401, "identifiants_invalides", "E-mail ou mot de passe incorrect.");
      }
      store.loggedIn = known.id;
      this.save();
      return json(200, session(known));
    }
    if (known) return fail(409, "email_deja_utilise", "Un compte existe déjà avec cet e-mail.", { field: "email" });
    const user = { id: crypto.randomUUID(), email, display_name: body.display_name ?? "" };
    store.users.push(user);
    store.loggedIn = user.id;
    store.conversations.push(...examples(user.id));
    this.save();
    return json(201, session(user));
  }

  private conversations(
    user: User | null,
    method: string,
    id: string | undefined,
    body: { title?: string },
    params: URLSearchParams,
  ): Response {
    if (!user) return fail(401, "connexion_requise", "Connecte-toi pour voir tes discussions.");
    const mine = this.store.conversations
      .filter((item) => item.userId === user.id)
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    if (!id) {
      const from = Number(params.get("cursor") ?? 0);
      const to = from + Number(params.get("limit") ?? 30);
      return json(200, { items: mine.slice(from, to).map(summary), next_cursor: to < mine.length ? String(to) : null });
    }
    const found = mine.find((item) => item.id === id);
    if (!found) return fail(404, "introuvable", "Cette discussion n’existe pas.");
    if (method === "DELETE") {
      this.store.conversations = this.store.conversations.filter((item) => item !== found);
      this.save();
      return new Response(null, { status: 204 });
    }
    if (method === "PATCH") {
      found.title = body.title ?? found.title;
      this.save();
      return json(200, summary(found));
    }
    this.finishLate(found);
    const before = params.get("before");
    const older = before ? found.messages.filter((item) => (item.position ?? 0) < Number(before)) : found.messages;
    const page = older.slice(-Number(params.get("limit") ?? 50));
    const result: Conversation = { ...summary(found), messages: page, has_more: page.length < older.length };
    return json(200, result);
  }

  private documents(id: string, sub: string | undefined, params: URLSearchParams): Response {
    if (id !== APPLE.id) return fail(404, "introuvable", "Ce document n’existe pas.");
    if (!sub) return json(200, APPLE);
    const limit = Number(params.get("limit") ?? 40);
    const [around, after, before] = ["around", "after", "before"].map((name) => params.get(name));
    let first = 1;
    if (around) first = Math.max(1, Number(around) - Math.floor(limit / 2));
    if (after) first = Number(after) + 1;
    if (before) first = Math.max(1, Number(before) - limit);
    const last = Math.min(APPLE.blocks, before ? Number(before) - 1 : first + limit - 1);
    const items = Array.from({ length: Math.max(0, last - first + 1) }, (_, index) => fakeBlock(first + index));
    return json(200, { items, has_before: first > 1, has_after: last < APPLE.blocks });
  }

  private chat(user: User | null, request: ChatRequest): Response {
    const owner = user?.id ?? "guest";
    if (this.busy.has(owner)) return fail(409, "question_en_cours", "Attends la fin de ta première question.");
    const quota = this.quota(user);
    if (quota.remaining === 0) {
      return fail(429, "quota_atteint", `Tu as utilisé tes ${quota.limit} questions du jour.`, { resets_at: quota.resets_at });
    }

    const now = new Date().toISOString();
    const questionId = crypto.randomUUID();
    let conversation: StoredConversation | null = null;
    if (user && "conversation_id" in request) {
      const wanted = request.conversation_id;
      conversation = this.store.conversations.find((item) => item.id === wanted && item.userId === user.id) ?? null;
      if (wanted && !conversation) return fail(404, "introuvable", "Cette discussion n’existe pas.");
      if (!conversation) {
        conversation = {
          id: crypto.randomUUID(),
          userId: user.id,
          title: request.question.slice(0, 80),
          updated_at: now,
          messages: [],
        };
        this.store.conversations.push(conversation);
      }
      const position = conversation.messages.length + 1;
      conversation.updated_at = now;
      conversation.messages.push(
        { id: crypto.randomUUID(), role: "user", position, content: request.question, created_at: now },
        unfinished(questionId, position + 1, now),
      );
    }
    this.count(user, 1);
    this.busy.add(owner);
    this.save();
    return new Response(this.stream(user, request.question, questionId, conversation), {
      status: 200,
      headers: { "Content-Type": "text/event-stream" },
    });
  }

  private stream(
    user: User | null,
    question: string,
    questionId: string,
    conversation: StoredConversation | null,
  ): ReadableStream<Uint8Array> {
    const encoder = new TextEncoder();
    const { answer, cut } = findScenario(question);
    return new ReadableStream<Uint8Array>({
      start: async (controller) => {
        const send = (event: string, data: object) => {
          try {
            controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
          } catch {
            // La page est partie. Le serveur finit quand même son travail.
          }
        };
        const started = Date.now();
        send("start", { question_id: questionId, conversation: conversation && { id: conversation.id, title: conversation.title } });
        await this.wait(900);
        for (const item of answer.steps) {
          await this.wait(600 + item.seconds * 250);
          send("step", item);
          if (cut) break;
        }
        this.busy.delete(user?.id ?? "guest");
        if (cut) {
          controller.error(new TypeError("network error"));
          return;
        }
        await this.wait(900);
        const message: AssistantMessage = {
          ...answer,
          id: questionId,
          role: "assistant",
          position: conversation ? conversation.messages.length : null,
          seconds: Math.max(0.1, (Date.now() - started) / 1000),
          created_at: new Date().toISOString(),
        };
        if (answer.status === "panne") this.count(user, -1);
        if (conversation) {
          conversation.messages = conversation.messages.map((item) => (item.id === questionId ? message : item));
          this.save();
        }
        send("answer", message);
        try {
          controller.close();
        } catch {
          // Même cas : la page est déjà partie.
        }
      },
    });
  }

  /** Une réponse coupée arrive 7 secondes après la question. */
  private finishLate(conversation: StoredConversation): void {
    if (this.busy.has(conversation.userId)) return;
    conversation.messages = conversation.messages.map((item, index, all) => {
      if (item.role === "user" || item.status !== "en_cours") return item;
      if (Date.now() - Date.parse(item.created_at) < 7000 * this.speed) return item;
      const { answer } = findScenario(all[index - 1]?.content ?? "");
      return { ...item, ...answer, seconds: 7 };
    });
    this.save();
  }

  private quota(user: User | null): Quota {
    const limit = user ? LIMITS.user : LIMITS.guest;
    const used = user ? (this.store.used[`${user.id} ${today()}`] ?? 0) : this.guestUsed;
    const reset = new Date();
    reset.setUTCHours(24, 0, 0, 0);
    return { limit, used, remaining: Math.max(0, limit - used), resets_at: reset.toISOString() };
  }

  private count(user: User | null, change: number): void {
    if (!user) {
      this.guestUsed += change;
      return;
    }
    const key = `${user.id} ${today()}`;
    this.store.used[key] = (this.store.used[key] ?? 0) + change;
    this.save();
  }

  private save(): void {
    this.storage.write(JSON.stringify(this.store));
  }

  private wait(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms * this.speed));
  }
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

function session(user: User): Session {
  return { access_token: `demo.${user.id}`, token_type: "bearer", expires_in: 900, user };
}

function summary({ id, title, updated_at }: StoredConversation) {
  return { id, title, updated_at };
}

function unfinished(id: string, position: number, created_at: string): AssistantMessage {
  return {
    id,
    role: "assistant",
    position,
    status: "en_cours",
    content: "",
    missing: [],
    evidence: [],
    steps: [] as Step[],
    seconds: 0,
    created_at,
  };
}

/** Deux anciennes discussions, pour voir la barre dès le premier compte. */
function examples(userId: string): StoredConversation[] {
  return [1, 2].flatMap((index) => {
    const scenario = SCENARIOS[index];
    if (!scenario) return [];
    const at = new Date(Date.now() - (index * 3 - 2) * 86_400_000).toISOString();
    return [
      {
        id: crypto.randomUUID(),
        userId,
        title: scenario.question,
        updated_at: at,
        messages: [
          { id: crypto.randomUUID(), role: "user" as const, position: 1, content: scenario.question, created_at: at },
          { ...unfinished(crypto.randomUUID(), 2, at), ...scenario.answer, seconds: 8.3 },
        ],
      },
    ];
  });
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function fail(status: number, code: ErrorCode, message: string, more: { resets_at?: string; field?: string } = {}): Response {
  return json(status, { error: { code, message, ...more } });
}
