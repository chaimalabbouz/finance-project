import { useEffect, useRef } from "react";
import { IS_DEMO } from "./api";
import { AuthPage } from "./components/AuthPage";
import { ChatPage } from "./components/ChatPage";
import { DemoBar } from "./components/DemoBar";
import { DocumentPage } from "./components/DocumentPage";
import { FullMessage } from "./components/FullMessage";
import { useApp } from "./state/app";
import { links, parseRoute, useHash } from "./state/route";

export const APP_NAME = "RAG Finance";

export function App() {
  const { phase, start, user } = useApp();
  const hash = useHash();
  const route = parseRoute(hash);

  // Le document s'ouvre par-dessus la discussion : celle d'un invité n'existe que dans cette page.
  const lastConversation = useRef<string | null>(null);
  if (route.page === "chat") lastConversation.current = route.conversationId;
  useEffect(() => {
    lastConversation.current = null;
  }, [user?.id]);

  return (
    <div className="app">
      {IS_DEMO && <DemoBar />}
      <div className="app-body">{content()}</div>
    </div>
  );

  function content() {
    if (phase === "loading") return <FullMessage title="Ouverture…" quiet />;
    if (phase === "unreachable") {
      return (
        <FullMessage title="Le serveur ne répond pas" text="Vérifie que l’API est démarrée, puis réessaie.">
          <button className="button primary" onClick={() => void start()}>
            Réessayer
          </button>
        </FullMessage>
      );
    }
    if (route.page === "login" || route.page === "register") return <AuthPage key={route.page} mode={route.page} />;
    if (route.page === "unknown") {
      return (
        <FullMessage title="Cette page n’existe pas">
          <a className="button primary" href={links.home}>
            Revenir au chat
          </a>
        </FullMessage>
      );
    }
    const conversationId = route.page === "chat" ? route.conversationId : lastConversation.current;
    const back = conversationId ? links.conversation(conversationId) : links.home;
    return (
      <>
        <div className="layer" inert={route.page === "document"}>
          <ChatPage conversationId={conversationId} />
        </div>
        {route.page === "document" && <DocumentPage key={hash} route={route} back={back} />}
      </>
    );
  }
}
