import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import type { ApiClient } from "../api/client";
import { ApiError, errorText, hasCode, NetworkError } from "../api/errors";
import type { ConversationSummary, Quota, Session, Step, User, UserMessage } from "../api/types";
import { guestHistory, isWaiting, localAnswer, newQuestion, settle, type ShownMessage } from "./messages";
import { go, links, parseRoute } from "./route";

interface OpenConversation {
  id: string;
  title: string;
  hasMore: boolean;
  messages: ShownMessage[];
}

/** La question en cours. `conversationId` est null pour un invité, et avant `start` pour une nouvelle discussion. */
export interface Pending {
  conversationId: string | null;
  question: UserMessage;
  steps: Step[];
}

export interface Notice {
  text: string;
  /** Propose un compte, quand un invité n'a plus de questions. */
  offerAccount?: boolean;
}

type Phase = "loading" | "unreachable" | "ready";
type OpenState = "idle" | "loading" | "missing" | "failed";

const POLL_MS = 3000;

function useAppState(api: ApiClient) {
  const [phase, setPhase] = useState<Phase>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [quota, setQuota] = useState<Quota | null>(null);
  const [guestMessages, setGuestMessages] = useState<ShownMessage[]>([]);
  const [list, setList] = useState<ConversationSummary[]>([]);
  const [listCursor, setListCursor] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [open, setOpen] = useState<OpenConversation | null>(null);
  const [openState, setOpenState] = useState<OpenState>("idle");
  const [pending, setPending] = useState<Pending | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [draft, setDraft] = useState("");
  const [expired, setExpired] = useState(false);

  const userRef = useRef<User | null>(null);
  const pendingRef = useRef<Pending | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const openIdRef = useRef<string | null>(null);
  openIdRef.current = open?.id ?? null;
  const expiredUser = useRef<string | null>(null);
  /** Change à chaque compte : une réponse arrivée trop tard pour l'ancien compte est jetée. */
  const owner = useRef(0);
  /** La discussion demandée en dernier : une plus ancienne qui arrive après est jetée. */
  const wanted = useRef<string | null>(null);

  const track = useCallback((value: Pending | null) => {
    pendingRef.current = value;
    setPending(value);
  }, []);

  const clear = useCallback(() => {
    owner.current += 1;
    wanted.current = null;
    abortRef.current?.abort();
    track(null);
    setGuestMessages([]);
    setList([]);
    setListCursor(null);
    setListError(null);
    setOpen(null);
    setOpenState("idle");
    setNotice(null);
    setQuota(null);
  }, [track]);

  const loadQuota = useCallback(async () => {
    const at = owner.current;
    try {
      const me = await api.me();
      if (at === owner.current) setQuota(me.quota);
    } catch {
      // Le compteur est un confort : sans lui, l'API refuse quand même au bon moment.
    }
  }, [api]);

  const loadList = useCallback(
    async (cursor: string | null = null) => {
      const at = owner.current;
      try {
        const page = await api.conversations(cursor);
        if (at !== owner.current) return;
        setList((old) => {
          if (!cursor) return page.items;
          const known = new Set(old.map((item) => item.id));
          return [...old, ...page.items.filter((item) => !known.has(item.id))];
        });
        setListCursor(page.next_cursor);
        setListError(null);
      } catch (error) {
        if (at === owner.current) setListError(errorText(error));
      }
    },
    [api],
  );

  // Compte

  useEffect(() => {
    api.onSession = ({ user: next }: Session) => {
      if (userRef.current?.id !== next.id) {
        const changed = userRef.current !== null;
        clear();
        userRef.current = next;
        // Un autre onglet a changé de compte : rien de l'ancien compte ne doit rester affiché.
        if (changed) {
          setDraft("");
          go(links.home, true);
        }
      }
      // La question gardée après une session finie ne doit pas être vue par quelqu'un d'autre.
      if (expiredUser.current && expiredUser.current !== next.id) setDraft("");
      expiredUser.current = null;
      setExpired(false);
      setUser(next);
    };
    api.onExpired = () => {
      const unsent = pendingRef.current?.question.content;
      if (unsent) setDraft(unsent);
      expiredUser.current = userRef.current?.id ?? null;
      clear();
      userRef.current = null;
      setUser(null);
      setExpired(true);
      go(links.login);
    };
  }, [api, clear]);

  const start = useCallback(async () => {
    setPhase("loading");
    try {
      await api.refresh();
    } catch (error) {
      if (!(error instanceof ApiError) || error.httpStatus !== 401) {
        setPhase("unreachable");
        return;
      }
      // 401 : c'est un invité, pas une erreur.
    }
    setPhase("ready");
  }, [api]);

  useEffect(() => void start(), [start]);

  const userId = user?.id ?? null;
  useEffect(() => {
    if (phase !== "ready") return;
    void loadQuota();
    if (userId) void loadList();
  }, [phase, userId, loadQuota, loadList]);

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch (error) {
      setNotice({ text: `Tu es encore connecté. ${errorText(error)}` });
      return;
    }
    clear();
    setDraft("");
    userRef.current = null;
    setUser(null);
    go(links.home);
  }, [api, clear]);

  // Discussions

  const openConversation = useCallback(
    async (id: string | null) => {
      wanted.current = id;
      setNotice(null);
      if (id && openIdRef.current === id) return;
      if (!id) {
        setOpen(null);
        setOpenState("idle");
        return;
      }
      setOpen(null);
      setOpenState("loading");
      const at = owner.current;
      const current = () => at === owner.current && wanted.current === id;
      try {
        const found = await api.conversation(id);
        if (!current()) return;
        setOpen({ id: found.id, title: found.title, hasMore: found.has_more, messages: found.messages });
        setOpenState("idle");
      } catch (error) {
        if (!current()) return;
        if (hasCode(error, "connexion_requise")) go(links.login);
        setOpenState(hasCode(error, "introuvable") || hasCode(error, "donnees_invalides") ? "missing" : "failed");
      }
    },
    [api],
  );

  const loadOlder = useCallback(async () => {
    const oldest = open?.messages.find((item) => item.position !== null)?.position;
    if (!open || oldest === null || oldest === undefined) return;
    try {
      const page = await api.conversation(open.id, oldest);
      setOpen((now) => {
        if (now?.id !== open.id) return now;
        const known = new Set(now.messages.map((item) => item.id));
        const older = page.messages.filter((item) => !known.has(item.id));
        return { ...now, hasMore: page.has_more, messages: [...older, ...now.messages] };
      });
    } catch (error) {
      setNotice({ text: errorText(error) });
    }
  }, [api, open]);

  const rename = useCallback(
    async (id: string, title: string) => {
      const saved = await api.rename(id, title);
      setList((old) => old.map((item) => (item.id === id ? saved : item)));
      setOpen((old) => (old?.id === id ? { ...old, title: saved.title } : old));
    },
    [api],
  );

  const remove = useCallback(
    async (id: string) => {
      try {
        await api.remove(id);
      } catch (error) {
        // Déjà supprimée dans un autre onglet : le résultat est le même.
        if (!hasCode(error, "introuvable")) throw error;
      }
      setList((old) => old.filter((item) => item.id !== id));
      if (wanted.current === id) go(links.home);
    },
    [api],
  );

  // Question

  const ask = useCallback(
    async (text: string) => {
      const content = text.trim();
      if (!content || pendingRef.current) return;
      const at = owner.current;
      const guest = userRef.current === null;
      const question = newQuestion(content);
      const conversationId = guest ? null : (open?.id ?? null);
      const abort = new AbortController();
      abortRef.current = abort;
      let current: Pending = { conversationId, question, steps: [] };
      let questionId: string | null = null;
      track(current);
      setNotice(null);
      setDraft("");

      const finish = (answer: ShownMessage) => {
        track(null);
        if (guest) {
          setGuestMessages((old) => [...old, question, answer]);
          return;
        }
        setOpen((old) =>
          old && old.id === current.conversationId ? { ...old, messages: settle(old.messages, question, answer) } : old,
        );
      };

      try {
        const request = guest
          ? { question: content, history: guestHistory(guestMessages) }
          : { question: content, conversation_id: conversationId };
        for await (const { event, data } of api.chat(request, abort.signal)) {
          if (at !== owner.current) return;
          if (event === "start") {
            questionId = data.question_id;
            if (data.conversation) {
              const { id, title } = data.conversation;
              const isNew = current.conversationId === null;
              current = { ...current, conversationId: id };
              track(current);
              setList((old) => [
                { id, title: old.find((item) => item.id === id)?.title ?? title, updated_at: question.created_at },
                ...old.filter((item) => item.id !== id),
              ]);
              // Si la personne a ouvert autre chose pendant ce temps, on ne la déplace pas.
              const route = parseRoute(window.location.hash);
              if (isNew && route.page === "chat" && route.conversationId === null) {
                wanted.current = id;
                setOpen({ id, title, hasMore: false, messages: [] });
                go(links.conversation(id), true);
              }
            }
          } else if (event === "step") {
            current = { ...current, steps: [...current.steps, data] };
            track(current);
          } else if (event === "answer") {
            finish(data);
          } else {
            finish(localAnswer(questionId ?? crypto.randomUUID(), "panne", data.message));
          }
        }
      } catch (error) {
        if (at !== owner.current || abort.signal.aborted) return;
        if (questionId === null) {
          // La question n'est pas partie : le texte revient dans la zone de texte.
          track(null);
          setDraft((now) => now || content);
          setNotice(refusal(error, guest));
          if (hasCode(error, "connexion_requise")) go(links.login);
        } else if (guest) {
          finish(localAnswer(questionId, "panne", "La connexion a été coupée et la réponse est perdue.", true));
        } else if (error instanceof NetworkError) {
          finish(localAnswer(questionId, "en_cours", ""));
        } else {
          finish(localAnswer(questionId, "panne", errorText(error)));
        }
      }
      void loadQuota();
    },
    [api, guestMessages, loadQuota, open, track],
  );

  // Une réponse « en_cours » sans flux ouvert : on relit la discussion jusqu'à la réponse.
  const waitingId =
    open && isWaiting(open.messages) && pending?.conversationId !== open.id ? open.id : null;
  useEffect(() => {
    if (!waitingId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const at = owner.current;
    const check = async () => {
      try {
        const found = await api.conversation(waitingId);
        if (stopped || at !== owner.current) return;
        if (!isWaiting(found.messages)) {
          setOpen((old) => {
            if (old?.id !== waitingId) return old;
            // Les messages plus anciens, chargés à la main, restent affichés.
            const fresh = new Set(found.messages.map((item) => item.id));
            const first = found.messages[0]?.position ?? 0;
            const older = old.messages.filter(
              (item) => !fresh.has(item.id) && item.position !== null && item.position < (first ?? 0),
            );
            return { ...old, messages: [...older, ...found.messages] };
          });
          void loadQuota();
          return;
        }
      } catch {
        // Le serveur ne répond pas encore : on réessaie.
      }
      if (!stopped) timer = setTimeout(check, POLL_MS);
    };
    timer = setTimeout(check, POLL_MS);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [api, waitingId, loadQuota]);

  return {
    api,
    phase,
    start,
    user,
    quota,
    expired,
    logout,
    guestMessages,
    list,
    listCursor,
    listError,
    loadList,
    open,
    openState,
    openConversation,
    loadOlder,
    rename,
    remove,
    pending,
    waiting: waitingId !== null,
    notice,
    draft,
    setDraft,
    ask,
  };
}

function refusal(error: unknown, guest: boolean): Notice {
  if (hasCode(error, "quota_atteint")) return { text: errorText(error), offerAccount: guest };
  return { text: errorText(error) };
}

type AppState = ReturnType<typeof useAppState>;
const Context = createContext<AppState | null>(null);

export function AppProvider({ api, children }: { api: ApiClient; children: ReactNode }) {
  const state = useAppState(api);
  return <Context.Provider value={state}>{children}</Context.Provider>;
}

export function useApp(): AppState {
  const value = useContext(Context);
  if (!value) throw new Error("useApp doit être utilisé dans AppProvider");
  return value;
}
