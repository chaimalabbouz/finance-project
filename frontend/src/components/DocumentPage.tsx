import { ArrowLeft, ExternalLink } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { BlockCursor } from "../api/client";
import { errorText } from "../api/errors";
import type { Block, DocumentInfo } from "../api/types";
import { plainDate, safeUrl } from "../lib/format";
import { useApp } from "../state/app";
import type { Route } from "../state/route";
import { Working } from "./Answer";
import { MarkedText } from "./MarkedText";
import { SourceTable } from "./SourceTable";

interface Props {
  route: Extract<Route, { page: "document" }>;
  back: string;
}

interface Loaded {
  items: Block[];
  hasBefore: boolean;
  hasAfter: boolean;
}

export function DocumentPage({ route, back }: Props) {
  const { api } = useApp();
  const [info, setInfo] = useState<DocumentInfo | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const scroller = useRef<HTMLDivElement>(null);
  const target = useRef<HTMLElement>(null);
  const top = useRef<HTMLDivElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const busy = useRef(false);
  /** La hauteur avant d'ajouter des blocs au-dessus, pour que le texte lu ne bouge pas. */
  const heightBefore = useRef<number | null>(null);

  useEffect(() => {
    let left = false;
    const load = async () => {
      setError(null);
      const cursor: BlockCursor = route.position === null ? null : { around: route.position };
      try {
        const [document, page] = await Promise.all([api.document(route.id), api.blocks(route.id, cursor)]);
        if (left) return;
        setInfo(document);
        setLoaded({ items: page.items, hasBefore: page.has_before, hasAfter: page.has_after });
      } catch (problem) {
        if (!left) setError(errorText(problem));
      }
    };
    void load();
    return () => {
      left = true;
    };
  }, [api, route.id, route.position, attempt]);

  const ready = loaded !== null;
  useLayoutEffect(() => {
    if (ready) target.current?.scrollIntoView({ block: "center" });
  }, [ready]);

  useLayoutEffect(() => {
    const box = scroller.current;
    if (box && heightBefore.current !== null) box.scrollTop += box.scrollHeight - heightBefore.current;
    heightBefore.current = null;
  }, [loaded]);

  const more = useCallback(
    async (side: "before" | "after") => {
      const edge = side === "before" ? loaded?.items[0] : loaded?.items.at(-1);
      if (!loaded || !edge || busy.current || !(side === "before" ? loaded.hasBefore : loaded.hasAfter)) return;
      busy.current = true;
      try {
        const page = await api.blocks(route.id, side === "before" ? { before: edge.position } : { after: edge.position });
        if (side === "before") heightBefore.current = scroller.current?.scrollHeight ?? null;
        setLoaded(
          side === "before"
            ? { ...loaded, items: [...page.items, ...loaded.items], hasBefore: page.has_before && page.items.length > 0 }
            : { ...loaded, items: [...loaded.items, ...page.items], hasAfter: page.has_after && page.items.length > 0 },
        );
        setMoreError(null);
      } catch (problem) {
        setMoreError(errorText(problem));
      } finally {
        busy.current = false;
      }
    },
    [api, loaded, route.id],
  );

  useEffect(() => {
    if (!ready || moreError || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) void more(entry.target === top.current ? "before" : "after");
        }
      },
      { root: scroller.current, rootMargin: "400px" },
    );
    if (top.current) observer.observe(top.current);
    if (bottom.current) observer.observe(bottom.current);
    return () => observer.disconnect();
  }, [ready, more, moreError]);

  const original = safeUrl(info?.url);
  let section: string | null = null;

  return (
    <div className="document">
      <header className="document-head">
        <a className="button" href={back}>
          <ArrowLeft aria-hidden="true" />
          Retour à la réponse
        </a>
        <div className="document-name">
          <h1>{info?.name ?? "Document"}</h1>
          {info && (
            <p>
              {info.form} · {plainDate(info.filing_date)}
            </p>
          )}
        </div>
        {original && (
          <a className="button" href={original} target="_blank" rel="noopener noreferrer">
            <ExternalLink aria-hidden="true" />
            Original sur sec.gov
          </a>
        )}
      </header>
      <div className="document-scroll" ref={scroller}>
        <article>
          {error && (
            <div className="breakdown">
              <h3>Le document ne s’ouvre pas</h3>
              <p>{error}</p>
              <button type="button" className="button" onClick={() => setAttempt(attempt + 1)}>
                Réessayer
              </button>
            </div>
          )}
          {!loaded && !error && <Working text="J’ouvre le document…" />}
          {loaded && (
            <p className="document-note">
              Ici, tu lis le texte du document, sans sa mise en page. L’original est sur sec.gov.
            </p>
          )}
          <div ref={top} />
          {loaded?.items.map((block) => {
            const heading = block.section && block.section !== section ? block.section : null;
            section = block.section ?? section;
            const isTarget = block.position === route.position;
            return (
              <section
                key={block.position}
                ref={isTarget ? target : undefined}
                className={`block${isTarget ? " target" : ""}`}
                aria-label={isTarget ? "Passage cité dans la réponse" : undefined}
              >
                {heading && <h2>{heading}</h2>}
                {block.kind === "table" ? (
                  <SourceTable lines={block.lines} cell={isTarget ? route.cell : null} />
                ) : (
                  <>
                    {block.kind === "image" && <p className="block-kind">Description d’une image</p>}
                    <div className="block-text">{isTarget ? <MarkedText text={block.text} /> : block.text}</div>
                  </>
                )}
              </section>
            );
          })}
          <div ref={bottom} />
          {moreError && (
            <div className="breakdown">
              <p>{moreError}</p>
              <button type="button" className="button" onClick={() => setMoreError(null)}>
                Réessayer
              </button>
            </div>
          )}
        </article>
      </div>
    </div>
  );
}
