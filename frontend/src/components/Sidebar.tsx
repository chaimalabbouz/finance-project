import { LogOut, Pencil, SquarePen, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { errorText } from "../api/errors";
import type { ConversationSummary } from "../api/types";
import { dayGroup, plural } from "../lib/format";
import { useApp } from "../state/app";
import { links } from "../state/route";
import { Brand } from "./Brand";

interface Props {
  currentId: string | null;
  visible: boolean;
  drawer: boolean;
  onCloseDrawer: () => void;
}

export function Sidebar({ currentId, visible, drawer, onCloseDrawer }: Props) {
  const { user, quota, list, listCursor, listError, loadList, logout, pending } = useApp();
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const groups = new Map<string, ConversationSummary[]>();
  for (const item of list) {
    const name = dayGroup(item.updated_at);
    groups.set(name, [...(groups.get(name) ?? []), item]);
  }

  return (
    <>
      {drawer && <div className="veil" onClick={onCloseDrawer} />}
      <aside
        className={`sidebar${visible ? "" : " hidden-wide"}${drawer ? " drawer" : ""}`}
        aria-label="Tes discussions"
        onKeyDown={(event) => {
          if (event.key === "Escape") onCloseDrawer();
        }}
      >
        <div className="sidebar-head">
          <Brand />
          <button type="button" className="icon-button only-narrow" aria-label="Fermer les discussions" onClick={onCloseDrawer}>
            <X aria-hidden="true" />
          </button>
        </div>
        <a className="button new-chat" href={links.home} onClick={onCloseDrawer}>
          <SquarePen aria-hidden="true" />
          Nouvelle discussion
        </a>
        <nav className="conversations" aria-label="Discussions">
          {listError && (
            <div className="list-error">
              <p>{listError}</p>
              <button type="button" className="button" onClick={() => void loadList()}>
                Réessayer
              </button>
            </div>
          )}
          {!listError && list.length === 0 && <p className="list-empty">Tes discussions seront ici.</p>}
          {[...groups].map(([name, items]) => (
            <section key={name}>
              <h2>{name}</h2>
              <ul>
                {items.map((item) =>
                  editing === item.id ? (
                    <li key={item.id}>
                      <Rename item={item} onDone={() => setEditing(null)} />
                    </li>
                  ) : (
                    <li key={item.id} className={item.id === currentId ? "current" : ""}>
                      <a
                        href={links.conversation(item.id)}
                        aria-current={item.id === currentId ? "page" : undefined}
                        title={item.title}
                        onClick={onCloseDrawer}
                      >
                        {item.title}
                      </a>
                      <button type="button" className="icon-button" aria-label={`Renommer « ${item.title} »`} onClick={() => setEditing(item.id)}>
                        <Pencil aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        aria-label={`Supprimer « ${item.title} »`}
                        disabled={pending?.conversationId === item.id}
                        onClick={() => setDeleting(item)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </li>
                  ),
                )}
              </ul>
            </section>
          ))}
          {listCursor && (
            <button type="button" className="button" onClick={() => void loadList(listCursor)}>
              Voir plus
            </button>
          )}
        </nav>
        <div className="account">
          <div>
            <p className="account-name">{user?.display_name || user?.email}</p>
            {quota && (
              <p className="account-quota">
                {quota.remaining > 0 ? `Encore ${plural(quota.remaining, "question")} aujourd’hui` : "Plus de questions aujourd’hui"}
              </p>
            )}
          </div>
          <button type="button" className="icon-button" aria-label="Se déconnecter" title="Se déconnecter" onClick={() => void logout()}>
            <LogOut aria-hidden="true" />
          </button>
        </div>
      </aside>
      {deleting && <DeleteDialog item={deleting} onClose={() => setDeleting(null)} />}
    </>
  );
}

function Rename({ item, onDone }: { item: ConversationSummary; onDone: () => void }) {
  const { rename } = useApp();
  const [title, setTitle] = useState(item.title);
  const [error, setError] = useState<string | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const closing = useRef(false);
  useEffect(() => field.current?.select(), []);

  const save = async () => {
    if (closing.current) return;
    const next = title.trim();
    closing.current = true;
    if (!next || next === item.title) {
      onDone();
      return;
    }
    try {
      await rename(item.id, next);
      onDone();
    } catch (problem) {
      closing.current = false;
      setError(errorText(problem));
    }
  };

  return (
    <form
      className="rename"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <input
        ref={field}
        value={title}
        maxLength={80}
        aria-label="Nouveau titre"
        onChange={(event) => setTitle(event.target.value)}
        onBlur={() => void save()}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.stopPropagation();
            closing.current = true;
            onDone();
          }
        }}
      />
      {error && <p className="field-error">{error}</p>}
    </form>
  );
}

function DeleteDialog({ item, onClose }: { item: ConversationSummary; onClose: () => void }) {
  const { remove } = useApp();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);

  const confirm = async () => {
    setBusy(true);
    try {
      await remove(item.id);
      onClose();
    } catch (problem) {
      setError(errorText(problem));
      setBusy(false);
    }
  };

  return (
    <dialog ref={dialog} className="dialog" onClose={onClose} aria-labelledby="delete-title">
      <h2 id="delete-title">Supprimer cette discussion ?</h2>
      <p>« {item.title} » et tous ses messages seront effacés. Tu ne pourras pas les récupérer.</p>
      {error && <p className="field-error">{error}</p>}
      <div className="dialog-buttons">
        <button type="button" className="button" onClick={onClose}>
          Annuler
        </button>
        <button type="button" className="button danger" disabled={busy} onClick={() => void confirm()}>
          Supprimer
        </button>
      </div>
    </dialog>
  );
}
