import { cleanup, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach } from "vitest";
import { ApiClient } from "../src/api/client";
import { App } from "../src/App";
import { FakeServer } from "../src/fake/server";
import { AppProvider } from "../src/state/app";

// jsdom ne dessine rien : il n'a pas ces fonctions du navigateur.
Element.prototype.scrollIntoView = () => {};
HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
window.matchMedia = ((query: string) => ({ matches: false, media: query })) as typeof window.matchMedia;

export function memoryStorage() {
  let text: string | null = null;
  return { read: () => text, write: (next: string) => void (text = next) };
}

export function openApp(storage = memoryStorage(), speed = 0) {
  const server = new FakeServer(storage, speed);
  render(
    <AppProvider api={new ApiClient(server.fetch)}>
      <App />
    </AppProvider>,
  );
  return { storage, server, person: userEvent.setup() };
}

export function useCleanPage() {
  beforeEach(() => {
    window.location.hash = "";
    localStorage.clear();
  });
  afterEach(cleanup);
}
