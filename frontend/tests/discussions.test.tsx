import { cleanup, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { memoryStorage, openApp, useCleanPage } from "./helpers";

type Person = ReturnType<typeof openApp>["person"];

async function register(person: Person, email = "sara@example.com") {
  await person.click(await screen.findByRole("link", { name: "Créer un compte" }));
  await person.type(await screen.findByLabelText("Nom"), "Sara");
  await person.type(screen.getByLabelText("E-mail"), email);
  await person.type(screen.getByLabelText("Mot de passe"), "une phrase assez longue");
  await person.click(screen.getByRole("button", { name: "Créer mon compte" }));
  await screen.findByRole("navigation", { name: "Discussions" });
}

describe("invité et connecté", () => {
  useCleanPage();

  it("invité : rien n'est écrit, et tout disparaît quand on recharge", async () => {
    const { person, storage } = openApp();
    await person.type(await screen.findByLabelText("Ta question"), "Mon secret{Enter}");
    await screen.findByText("Mon secret");
    await screen.findByRole("button", { name: "Copier" });
    expect(storage.read() ?? "").not.toContain("secret");
    expect(localStorage.length + sessionStorage.length).toBe(0);
    cleanup();
    openApp(storage);
    await screen.findByLabelText("Ta question");
    expect(screen.queryByText("Mon secret")).toBeNull();
  });

  it("connecté : la discussion est dans la barre et revient après un rechargement", async () => {
    const { person, storage } = openApp();
    await register(person);
    await person.type(await screen.findByLabelText("Ta question"), "Bonjour !{Enter}");
    await screen.findByText(/rapports SEC et je te montre/);
    const bar = screen.getByRole("navigation", { name: "Discussions" });
    expect(within(bar).getByRole("link", { name: "Bonjour !" })).toBeTruthy();
    expect(screen.getAllByText(/rapports SEC et je te montre/)).toHaveLength(1);
    cleanup();
    openApp(storage);
    expect(await screen.findByText(/rapports SEC et je te montre/)).toBeTruthy();
  });

  it("connecté coupé : la réponse arrive quand même", async () => {
    const { person } = openApp();
    await register(person);
    await person.type(await screen.findByLabelText("Ta question"), "Exemple de connexion coupée{Enter}");
    expect(await screen.findByText(/La réponse n’est pas finie/)).toBeTruthy();
    expect(await screen.findByText(/La hausse vient surtout/, {}, { timeout: 6000 })).toBeTruthy();
  });

  it("renomme puis supprime une discussion", async () => {
    const { person } = openApp();
    await register(person);
    const bar = screen.getByRole("navigation", { name: "Discussions" });
    await person.click((await within(bar).findAllByRole("button", { name: /^Renommer/ }))[0]!);
    const field = screen.getByLabelText("Nouveau titre");
    await person.clear(field);
    await person.type(field, "Marge d'Apple{Enter}");
    await within(bar).findByRole("link", { name: "Marge d'Apple" });
    await person.click(within(bar).getByRole("button", { name: /^Supprimer « Marge d'Apple/ }));
    await person.click(screen.getByText("Supprimer", { selector: ".dialog button" }));
    await waitFor(() => expect(within(bar).queryByRole("link", { name: "Marge d'Apple" })).toBeNull());
  });

  it("déconnexion : rien de l'ancien compte ne reste affiché", async () => {
    const { person } = openApp();
    await register(person);
    await person.type(await screen.findByLabelText("Ta question"), "Mon secret{Enter}");
    await screen.findByRole("button", { name: "Copier" });
    await person.click(screen.getByRole("button", { name: "Se déconnecter" }));
    await screen.findByRole("link", { name: "Se connecter" });
    expect(document.body.textContent).not.toContain("Mon secret");
  });

  it("la discussion d'un autre compte n'existe pas", async () => {
    const storage = memoryStorage();
    const { person } = openApp(storage);
    await register(person, "ali@example.com");
    await person.type(await screen.findByLabelText("Ta question"), "Bonjour !{Enter}");
    await screen.findByText(/rapports SEC et je te montre/);
    const address = window.location.hash;
    await person.click(screen.getByRole("button", { name: "Se déconnecter" }));
    await register(person, "sara@example.com");
    window.location.hash = address;
    expect(await screen.findByText("Cette page n’existe pas")).toBeTruthy();
  });
});
