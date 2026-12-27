import { describe, expect, it, vi } from "vitest";
import { ApiClient } from "../src/api/client";
import { NetworkError } from "../src/api/errors";
import { readEvents } from "../src/api/sse";
import type { ChatEvent, Evidence } from "../src/api/types";
import { numberEvidence, parseReference, withoutCitations } from "../src/lib/citations";
import { newQuestion, guestHistory, localAnswer } from "../src/state/messages";

const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const session = (token: string) => ({ access_token: token, token_type: "bearer", expires_in: 900, user: { id: "1", email: "a@b.c", display_name: "A" } });
const me = { user: null, quota: { limit: 5, used: 0, remaining: 5, resets_at: "2026-12-28T00:00:00Z" } };

function stream(...parts: string[]) {
  const bytes = new TextEncoder().encode(parts.join(""));
  return new ReadableStream<Uint8Array>({
    start(controller) {
      // Un octet à la fois : les « é » et les lignes sont coupés au milieu.
      for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
      controller.close();
    },
  });
}

async function collect(client: ApiClient) {
  const events: ChatEvent[] = [];
  for await (const event of client.chat({ question: "q", history: [] }, new AbortController().signal)) events.push(event);
  return events;
}

describe("flux SSE", () => {
  it("lit les événements coupés n'importe où et ignore les pings", async () => {
    const events = [];
    for await (const event of readEvents(stream(": ping\r\n\r\n", 'event: step\r\ndata: {"a":"é"}\r\n\r\n', "event: answer\ndata: 1\n\n"))) events.push(event);
    expect(events).toEqual([
      { event: "step", data: '{"a":"é"}' },
      { event: "answer", data: "1" },
    ]);
  });

  it("un flux fini sans réponse est une coupure", async () => {
    const client = new ApiClient(async () => new Response(stream('event: start\ndata: {"question_id":"1","conversation":null}\n\n')));
    await expect(collect(client)).rejects.toBeInstanceOf(NetworkError);
  });

  it("lit l'erreur enveloppée du serveur", async () => {
    const client = new ApiClient(async () => new Response(stream('event: error\ndata: {"error":{"code":"erreur_interne","message":"Oups"}}\n\n')));
    expect(await collect(client)).toEqual([{ event: "error", data: { code: "erreur_interne", message: "Oups" } }]);
  });
});

describe("jeton", () => {
  it("expiré : un seul nouveau jeton pour deux demandes, puis elles recommencent", async () => {
    let refreshes = 0;
    const client = new ApiClient(async (url, init) => {
      if (url === "/api/auth/login") return reply(200, session("vieux"));
      if (url === "/api/auth/refresh") {
        refreshes += 1;
        return reply(200, session("neuf"));
      }
      const token = new Headers(init?.headers).get("Authorization");
      return token === "Bearer neuf" ? reply(200, me) : reply(401, { error: { code: "jeton_invalide", message: "" } });
    });
    await client.login("a@b.c", "x");
    await Promise.all([client.me(), client.me()]);
    expect(refreshes).toBe(1);
  });

  it("cookie refusé : la session est finie, sans boucle et sans passer en invité en silence", async () => {
    const calls: string[] = [];
    const client = new ApiClient(async (url) => {
      calls.push(url);
      if (url === "/api/auth/login") return reply(200, session("vieux"));
      const code = url === "/api/auth/refresh" ? "connexion_requise" : "jeton_invalide";
      return reply(401, { error: { code, message: "" } });
    });
    client.onExpired = vi.fn();
    await client.login("a@b.c", "x");
    await expect(client.me()).rejects.toMatchObject({ code: "connexion_requise" });
    expect(client.onExpired).toHaveBeenCalledOnce();
    expect(calls).toEqual(["/api/auth/login", "/api/me", "/api/auth/refresh"]);
  });
});

describe("numéros", () => {
  const evidence = ["C1", "C2", "R1", "T1"].map((id) => ({ id })) as Evidence[];

  it("suivent l'ordre du texte, puis les preuves des calculs", () => {
    expect(numberEvidence("a [T1_3_2] b [R1, T1]", evidence).map((item) => item.id)).toEqual(["T1", "R1", "C1", "C2"]);
  });

  it("[T1_3_2] désigne la ligne 3 et le 2e montant", () => {
    expect(parseReference("T1_3_2")).toEqual({ raw: "T1_3_2", id: "T1", cell: { line: 3, column: 2 } });
  });

  it("le texte copié n'a plus de numéros", () => {
    expect(withoutCitations("391,0 milliards USD [C1][C2], soit +2,0 % [R1].")).toBe("391,0 milliards USD, soit +2,0 %.");
  });
});

it("l'historique d'un invité garde 6 messages et saute les pannes", () => {
  const answered = (text: string) => [newQuestion(text), { ...localAnswer(text, "panne", `r${text}`), status: "complete" as const }];
  const messages = [...answered("1"), ...answered("2"), newQuestion("x"), localAnswer("x", "panne", ""), ...answered("3"), ...answered("4")];
  expect(guestHistory(messages).map((item) => item.content)).toEqual(["2", "r2", "3", "r3", "4", "r4"]);
});
