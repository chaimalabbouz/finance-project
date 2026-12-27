import { Menu, PanelLeft } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { AssistantMessage } from "../api/types";
import { numberEvidence, type Reference } from "../lib/citations";
import { useApp } from "../state/app";
import { withoutPending } from "../state/messages";
import { links } from "../state/route";
import { Answer, Working } from "./Answer";
import { Brand } from "./Brand";
import { Composer } from "./Composer";
import { EvidencePanel } from "./EvidencePanel";
import { FullMessage } from "./FullMessage";
import { GuestHome } from "./GuestHome";
import { Sidebar } from "./Sidebar";
import { StepList } from "./Steps";
import { Welcome } from "./Welcome";

interface Shown {
  message: AssistantMessage;
  reference: Reference;
}

export function ChatPage({ conversationId }: { conversationId: string | null }) {
  const app = useApp();
  const { user, open, openState, openConversation, guestMessages, pending, quota, ask } = app;
  const [shown, setShown] = useState<Shown | null>(null);
  /** Change à chaque question choisie dans l'accueil, pour y placer le curseur. */
  const [picks, setPicks] = useState(0);
  const [drawer, setDrawer] = useState(false);
  const [sidebar, setSidebar] = useState(true);
  const opener = useRef<HTMLElement | null>(null);
  const lastQuestion = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);

  const userId = user?.id;
  useEffect(() => {
    void openConversation(conversationId);
    setShown(null);
    setDrawer(false);
  }, [conversationId, userId, openConversation]);

  const here = pending !== null && pending.conversationId === (user ? conversationId : null);
  const stored = user ? (open?.messages ?? []) : guestMessages;
  const messages = useMemo(
    () => (here && pending ? withoutPending(stored, pending.question) : stored),
    [here, pending, stored],
  );

  // La question reste visible pendant la recherche. La réponse se lit ensuite depuis son début.
  const pendingId = here ? pending?.question.id : undefined;
  const stepCount = here ? pending?.steps.length : 0;
  useEffect(() => {
    if (pendingId) end.current?.scrollIntoView({ block: "end" });
  }, [pendingId, stepCount]);
  const lastId = messages.at(-1)?.id;
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!lastId || pendingId) return;
    const sameChat = opened.current === (open?.id ?? "guest");
    opened.current = open?.id ?? "guest";
    if (sameChat) lastQuestion.current?.scrollIntoView({ block: "start", behavior: "smooth" });
    else end.current?.scrollIntoView({ block: "end" });
  }, [lastId, pendingId, open?.id]);

  const show = useCallback((message: AssistantMessage, reference: Reference) => {
    opener.current = document.activeElement as HTMLElement | null;
    setShown({ message, reference });
  }, []);
  const pick = (question: string) => {
    app.setDraft(question);
    setPicks(picks + 1);
  };
  const close = () => {
    setShown(null);
    opener.current?.focus();
  };

  if (user && conversationId && openState === "missing") {
    return (
      <FullMessage title="Cette page n’existe pas" text="La discussion a peut-être été supprimée.">
        <a className="button primary" href={links.home}>
          Nouvelle discussion
        </a>
      </FullMessage>
    );
  }

  const isEmpty = messages.length === 0 && !here && !conversationId;
  const lastQuestionIndex = messages.findLastIndex((item) => item.role === "user");
  let blocked: string | null = null;
  if (pending) blocked = here ? "Attends la fin de la réponse." : "Une question est en cours dans une autre discussion.";
  else if (app.waiting) blocked = "Attends la fin de la réponse.";
  else if (openState === "loading") blocked = "La discussion s’ouvre.";
  else if (openState === "failed") blocked = "La discussion n’est pas ouverte.";

  return (
    <div className={`chat-page${shown ? " with-panel" : ""}`}>
      {user && <Sidebar currentId={conversationId} visible={sidebar} drawer={drawer} onCloseDrawer={() => setDrawer(false)} />}
      <main className="chat">
        <header className="chat-head">
          {user ? (
            <>
              <button type="button" className="icon-button only-narrow" aria-label="Ouvrir les discussions" onClick={() => setDrawer(true)}>
                <Menu aria-hidden="true" />
              </button>
              <button
                type="button"
                className="icon-button only-wide"
                aria-label={sidebar ? "Cacher les discussions" : "Afficher les discussions"}
                aria-expanded={sidebar}
                onClick={() => setSidebar(!sidebar)}
              >
                <PanelLeft aria-hidden="true" />
              </button>
              <h1>{open?.title ?? ""}</h1>
            </>
          ) : (
            <>
              <Brand />
              <span className="guest-note">Mode invité : ta discussion disparaît quand tu fermes la page.</span>
              <a className="button" href={links.login}>
                Se connecter
              </a>
              <a className="button primary" href={links.register}>
                Créer un compte
              </a>
            </>
          )}
        </header>

        <div className="scroll">
          {isEmpty ? (
            user ? (
              <Welcome />
            ) : (
              <GuestHome onPick={pick} />
            )
          ) : (
            <div className="messages">
              {openState === "loading" && <Working text="J’ouvre la discussion…" />}
              {openState === "failed" && (
                <div className="breakdown">
                  <h3>La discussion ne s’ouvre pas</h3>
                  <button type="button" className="button" onClick={() => void openConversation(conversationId)}>
                    Réessayer
                  </button>
                </div>
              )}
              {user && open?.hasMore && (
                <button type="button" className="button load-older" onClick={() => void app.loadOlder()}>
                  Voir les messages plus anciens
                </button>
              )}
              {messages.map((message, index) => {
                if (message.role === "user") {
                  return <Question key={message.id} text={message.content} anchor={index === lastQuestionIndex ? lastQuestion : undefined} />;
                }
                const previous = messages[index - 1];
                const canRetry = index === messages.length - 1 && !pending && previous?.role === "user" && quota?.remaining !== 0;
                return (
                  <Answer
                    key={message.id}
                    message={message}
                    active={shown?.message.id === message.id ? shown.reference.raw : null}
                    onOpen={show}
                    onRetry={canRetry ? () => void ask(previous.content) : null}
                  />
                );
              })}
              {here && pending && (
                <>
                  <Question text={pending.question.content} />
                  <div className="answer" role="status">
                    <StepList steps={pending.steps} />
                    <Working text={pending.steps.length === 0 ? "Je lis ta question…" : "Je continue…"} />
                  </div>
                </>
              )}
            </div>
          )}
          <div ref={end} />
        </div>

        <Composer focusKey={`${conversationId ?? "new"} ${lastId ?? ""} ${picks}`} blocked={blocked} />
      </main>
      {shown && (
        <EvidencePanel
          items={numberEvidence(shown.message.content, shown.message.evidence)}
          shown={shown.reference}
          onShow={(reference) => setShown({ ...shown, reference })}
          onClose={close}
        />
      )}
    </div>
  );
}

function Question({ text, anchor }: { text: string; anchor?: React.Ref<HTMLDivElement> }) {
  return (
    <div className="question" ref={anchor}>
      <p>{text}</p>
    </div>
  );
}
