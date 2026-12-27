import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { SCENARIOS } from "../src/fake/data";
import { openApp, useCleanPage } from "./helpers";

const question = (name: string) => SCENARIOS.find((item) => item.name === name)!.question;

async function ask(person: ReturnType<typeof openApp>["person"], text: string) {
  await person.type(await screen.findByLabelText("Ta question"), `${text}{Enter}`);
}

describe("les statuts et les preuves", () => {
  useCleanPage();

  it("complete : les numéros ouvrent la case, le chiffre, le calcul et le passage", async () => {
    const { person } = openApp();
    await ask(person, question("Réponse complète"));
    const [cell] = await screen.findAllByRole("button", { name: /^Preuve 4 : Ventes par produit/ });
    expect(document.body.textContent).not.toMatch(/\b[PTCR]\d/);

    await person.click(cell!);
    const panel = await screen.findByRole("complementary", { name: "Preuves" });
    expect(panel.querySelector("mark")?.textContent).toBe("96,169");

    const number = (label: RegExp) => within(panel).getAllByRole("button", { name: label })[0]!;
    await person.click(number(/^Preuve 1 :/));
    expect(within(panel).getByText("391,035 milliards USD")).toBeTruthy();
    await person.click(number(/^Preuve 3 :/));
    expect(within(panel).getByText("Calcul")).toBeTruthy();
    expect(panel.querySelector(".formula")?.textContent).toBe("(1 − 2) / 2");
    await person.click(number(/^Preuve 5 :/));
    expect(panel.querySelector(".passage")?.textContent).toContain("Services net sales increased");
  });

  it("les étapes sont cachées, puis visibles avec le bouton, sans parler d'agent", async () => {
    const { person } = openApp();
    await ask(person, question("Réponse partielle"));
    const button = await screen.findByRole("button", { name: /Voir comment j’ai trouvé/ });
    expect(screen.getByText("Cette source n’a pas répondu.").closest("[hidden]")).toBeTruthy();
    expect(button.getAttribute("aria-expanded")).toBe("false");
    await person.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("Cette source n’a pas répondu.").closest("[hidden]")).toBeNull();
    expect(document.body.textContent).not.toMatch(/\bagents?\b/i);
  });

  it.each([
    ["Réponse partielle", "Ce qui manque"],
    ["Rien trouvé", "Ce qui manque"],
    ["Hors des documents SEC", "Hors des documents SEC"],
    ["Demande de précision", "De quelle entreprise et de quelle année parles-tu ?"],
    ["Conversation", /Je cherche la réponse dans ses rapports SEC/],
    ["Panne", "Problème technique"],
  ])("%s", async (name, expected) => {
    const { person } = openApp();
    await ask(person, question(name));
    expect(await screen.findByText(expected)).toBeTruthy();
  });

  it("panne : la question est rendue au compteur et on peut réessayer", async () => {
    const { person } = openApp();
    for (let count = 0; count < 6; count += 1) {
      await ask(person, question("Panne"));
      await waitFor(() => expect(screen.getAllByText("Problème technique")).toHaveLength(count + 1));
    }
    expect(screen.getByRole("button", { name: "Réessayer" })).toBeTruthy();
  });

  it("invité coupé : la réponse est perdue, on propose de reposer la question", async () => {
    const { person } = openApp();
    await ask(person, question("Connexion coupée"));
    expect(await screen.findByRole("button", { name: "Reposer la question" })).toBeTruthy();
  });

  it("invité : après 5 questions, la limite et le compte sont proposés", async () => {
    const { person } = openApp();
    for (let count = 1; count <= 5; count += 1) {
      await ask(person, "Bonjour !");
      await waitFor(() => expect(screen.getAllByText(/rapports SEC/)).toHaveLength(count));
    }
    expect(await screen.findByText(/Tu as utilisé tes 5 questions du jour/)).toBeTruthy();
  });
});
