import { ApiClient } from "./client";

export const IS_DEMO = import.meta.env.MODE === "demo";

/** En démonstration, seul `fetch` est remplacé. Le faux serveur n'est pas mis dans la version finale. */
export async function createApi(): Promise<ApiClient> {
  if (import.meta.env.MODE === "demo") {
    const { FakeServer } = await import("../fake/server");
    const key = "rag-finance-demo";
    const server = new FakeServer({
      read: () => {
        try {
          return localStorage.getItem(key);
        } catch {
          return null;
        }
      },
      write: (text) => {
        try {
          localStorage.setItem(key, text);
        } catch {
          // Navigation privée : la démonstration marche, mais ne garde rien.
        }
      },
    });
    return new ApiClient(server.fetch);
  }
  return new ApiClient((url, init) => fetch(url, init));
}
