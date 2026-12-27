import { useSyncExternalStore } from "react";
import type { Cell } from "../lib/citations";

/** Les pages de l'interface. L'adresse est après « # », donc tout marche sans réglage du serveur. */
export type Route =
  | { page: "chat"; conversationId: string | null }
  | { page: "document"; id: string; position: number | null; cell: Cell | null }
  | { page: "login" }
  | { page: "register" }
  | { page: "unknown" };

export function parseRoute(hash: string): Route {
  const [path = "", search = ""] = hash.replace(/^#\/?/, "").split("?");
  const [area = "", id = ""] = path.split("/");
  if (area === "") return { page: "chat", conversationId: null };
  if (area === "discussion" && id) return { page: "chat", conversationId: safeDecode(id) };
  if (area === "connexion") return { page: "login" };
  if (area === "inscription") return { page: "register" };
  if (area === "document" && id) {
    const params = new URLSearchParams(search);
    const cell = /^(\d+)_(\d+)$/.exec(params.get("case") ?? "");
    const position = params.get("position");
    return {
      page: "document",
      id: safeDecode(id),
      position: position && /^\d+$/.test(position) ? Number(position) : null,
      cell: cell ? { line: Number(cell[1]), column: Number(cell[2]) } : null,
    };
  }
  return { page: "unknown" };
}

export const links = {
  home: "#/",
  login: "#/connexion",
  register: "#/inscription",
  conversation: (id: string) => `#/discussion/${encodeURIComponent(id)}`,
  document: (id: string, position: number | null, cell: Cell | null) => {
    const params = new URLSearchParams();
    if (position !== null) params.set("position", String(position));
    if (cell) params.set("case", `${cell.line}_${cell.column}`);
    const search = params.toString();
    return `#/document/${encodeURIComponent(id)}${search ? `?${search}` : ""}`;
  },
};

export function go(link: string, replace = false): void {
  if (!replace) {
    window.location.hash = link;
    return;
  }
  history.replaceState(null, "", link);
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

const subscribe = (listener: () => void) => {
  window.addEventListener("hashchange", listener);
  return () => window.removeEventListener("hashchange", listener);
};

export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}

function safeDecode(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}
