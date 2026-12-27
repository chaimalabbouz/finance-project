import { ArrowUp } from "lucide-react";
import { useEffect, useLayoutEffect, useRef } from "react";
import { plural, resetText } from "../lib/format";
import { useApp } from "../state/app";
import { links } from "../state/route";

const MAX = 2000;

export function Composer({ focusKey, blocked }: { focusKey: string; blocked: string | null }) {
  const { draft, setDraft, ask, quota, notice, user } = useApp();
  const field = useRef<HTMLTextAreaElement>(null);
  const empty = quota?.remaining === 0;
  const canSend = draft.trim().length > 0 && draft.length <= MAX && !blocked && !empty;

  // Le curseur revient ici après chaque réponse, donc aussi quand l'assistant demande une précision.
  useEffect(() => {
    if (window.matchMedia("(pointer: fine)").matches) field.current?.focus({ preventScroll: true });
  }, [focusKey]);

  useLayoutEffect(() => {
    const area = field.current;
    if (!area) return;
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight}px`;
  }, [draft]);

  const send = () => {
    if (canSend) void ask(draft);
  };

  return (
    <div className="composer-zone">
      {empty ? (
        <div className="notice" role="status">
          <p>
            Tu as utilisé tes {plural(quota.limit, "question")} du jour. Le compteur repart {resetText(quota.resets_at)}.
          </p>
          {!user && (
            <a className="button" href={links.register}>
              Créer un compte
            </a>
          )}
        </div>
      ) : (
        notice && (
          <div className="notice" role="alert">
            <p>{notice.text}</p>
            {notice.offerAccount && (
              <a className="button" href={links.register}>
                Créer un compte
              </a>
            )}
          </div>
        )
      )}
      <form
        className="composer"
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        <textarea
          ref={field}
          rows={1}
          value={draft}
          autoComplete="off"
          aria-label="Ta question"
          placeholder="Pose une question sur une entreprise"
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              send();
            }
          }}
        />
        <button type="submit" className="send" aria-label="Envoyer" disabled={!canSend}>
          <ArrowUp aria-hidden="true" />
        </button>
      </form>
      <p className="composer-note">
        {draft.length > MAX * 0.9 && (
          <strong className={draft.length > MAX ? "too-long" : ""}>
            {draft.length} / {MAX} caractères.{" "}
          </strong>
        )}
        {blocked ? `${blocked} ` : null}
        Ta question est envoyée à un service d’IA externe. N’écris pas d’information privée.
      </p>
    </div>
  );
}
