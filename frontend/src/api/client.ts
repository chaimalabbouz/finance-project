import { hasCode, NetworkError, readError } from "./errors";
import { readEvents } from "./sse";
import type {
  BlockPage,
  ChatEvent,
  ChatRequest,
  Conversation,
  ConversationPage,
  ConversationSummary,
  DocumentInfo,
  Me,
  Session,
} from "./types";

type Fetch = (url: string, init?: RequestInit) => Promise<Response>;
export type BlockCursor = { around: number } | { after: number } | { before: number } | null;

/** Les 12 routes du contrat. Le jeton court reste ici, en mémoire : il n'est jamais écrit dans le navigateur. */
export class ApiClient {
  /** Appelée à chaque nouveau jeton. Un autre onglet a pu changer de compte. */
  onSession: (session: Session) => void = () => {};
  /** Appelée quand la connexion est finie et que le cookie ne suffit plus. */
  onExpired: () => void = () => {};

  private token: string | null = null;
  private refreshing: Promise<Session> | null = null;
  private readonly fetch: Fetch;

  constructor(fetchImpl: Fetch) {
    this.fetch = fetchImpl;
  }

  // Compte

  async register(email: string, password: string, displayName: string): Promise<Session> {
    return this.open("/api/auth/register", { email, password, display_name: displayName });
  }

  async login(email: string, password: string): Promise<Session> {
    return this.open("/api/auth/login", { email, password });
  }

  /** Un seul appel à la fois : deux appels en même temps enverraient deux fois le même cookie. */
  refresh(): Promise<Session> {
    this.refreshing ??= this.open("/api/auth/refresh").finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  async logout(): Promise<void> {
    await this.check(await this.send("/api/auth/logout", { method: "POST" }));
    this.token = null;
  }

  me(): Promise<Me> {
    return this.json("/api/me");
  }

  // Discussions

  conversations(cursor: string | null = null): Promise<ConversationPage> {
    return this.json(`/api/conversations?${query({ limit: 30, cursor })}`);
  }

  conversation(id: string, before: number | null = null): Promise<Conversation> {
    return this.json(`/api/conversations/${encodeURIComponent(id)}?${query({ limit: 50, before })}`);
  }

  rename(id: string, title: string): Promise<ConversationSummary> {
    return this.json(`/api/conversations/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    });
  }

  async remove(id: string): Promise<void> {
    await this.authorized(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" });
  }

  // Documents

  document(id: string): Promise<DocumentInfo> {
    return this.json(`/api/documents/${encodeURIComponent(id)}`);
  }

  blocks(id: string, cursor: BlockCursor): Promise<BlockPage> {
    return this.json(`/api/documents/${encodeURIComponent(id)}/blocks?${query({ ...cursor, limit: 40 })}`);
  }

  // Question

  /**
   * Avant `start`, un refus de l'API arrive comme ApiError.
   * Si le flux s'arrête sans `answer` ni `error`, c'est une coupure : NetworkError.
   */
  async *chat(request: ChatRequest, signal: AbortSignal): AsyncGenerator<ChatEvent> {
    const response = await this.authorized("/api/chat", {
      method: "POST",
      body: JSON.stringify(request),
      headers: { Accept: "text/event-stream" },
      signal,
    });
    if (!response.body) throw new NetworkError();

    let finished = false;
    try {
      for await (const { event, data } of readEvents(response.body)) {
        if (event !== "start" && event !== "step" && event !== "answer" && event !== "error") continue;
        const parsed = JSON.parse(data);
        finished = event === "answer" || event === "error";
        // Le contrat ne dit pas si l'erreur est enveloppée dans {"error": ...} : les deux formes passent.
        yield { event, data: event === "error" ? (parsed.error ?? parsed) : parsed } as ChatEvent;
        if (finished) return;
      }
    } catch (error) {
      if (signal.aborted) throw error;
      throw new NetworkError("La connexion a été coupée.");
    }
    if (!finished) throw new NetworkError("La connexion a été coupée.");
  }

  // Outils

  private async open(url: string, body?: object): Promise<Session> {
    const response = await this.send(url, { method: "POST", body: body && JSON.stringify(body) });
    await this.check(response);
    const session = (await response.json()) as Session;
    this.token = session.access_token;
    this.onSession(session);
    return session;
  }

  private async json<T>(url: string, init?: RequestInit): Promise<T> {
    return (await this.authorized(url, init)).json() as Promise<T>;
  }

  /** Jeton expiré : on en demande un nouveau une fois, puis on recommence. */
  private async authorized(url: string, init: RequestInit = {}): Promise<Response> {
    const sentWith = this.token;
    try {
      return await this.check(await this.send(url, init));
    } catch (error) {
      if (!sentWith || !hasCode(error, "jeton_invalide")) throw error;
    }
    try {
      // Un autre appel a peut-être déjà obtenu le nouveau jeton.
      if (this.token === sentWith) await this.refresh();
    } catch (error) {
      if (!(error instanceof NetworkError) && !hasCode(error, "erreur_interne")) {
        this.token = null;
        this.onExpired();
      }
      throw error;
    }
    return this.check(await this.send(url, init));
  }

  private async send(url: string, init: RequestInit): Promise<Response> {
    const headers = new Headers(init.headers);
    if (init.body) headers.set("Content-Type", "application/json");
    if (this.token && !url.startsWith("/api/auth/")) headers.set("Authorization", `Bearer ${this.token}`);
    try {
      return await this.fetch(url, { ...init, headers, credentials: "same-origin" });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new NetworkError();
    }
  }

  private async check(response: Response): Promise<Response> {
    if (!response.ok) throw await readError(response);
    return response;
  }
}

function query(values: Record<string, string | number | null | undefined>): string {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) {
    if (value !== null && value !== undefined) params.set(name, String(value));
  }
  return params.toString();
}
