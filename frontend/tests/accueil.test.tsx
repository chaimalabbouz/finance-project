import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { openApp, useCleanPage } from "./helpers";

describe("accueil sans connexion", () => {
  useCleanPage();

  it("l'exemple change de preuve quand on clique, sans utiliser de question", async () => {
    const { person } = openApp();
    const example = await screen.findByRole("region", { name: "Exemple de réponse" });
    expect(example.querySelector("mark")?.textContent).toBe("96,169");
    await person.click(within(example).getByRole("button", { name: /^Preuve 2 :/ }));
    expect(example.querySelector("mark")?.textContent).toContain("Services net sales increased");
    await person.click(within(example).getByRole("button", { name: "Un calcul" }));
    expect(example.querySelector(".formula")?.textContent).toBe("(3 − 2) / 2");
    expect(await screen.findByText(/tu as 5 questions par jour/)).toBeTruthy();
  });

  it("une question choisie se place dans la zone de texte et n'est pas envoyée", async () => {
    const { person } = openApp();
    await person.click(await screen.findByRole("button", { name: "NVIDIA" }));
    const question = "Quel est le chiffre d’affaires de NVIDIA pour l’exercice 2025 ?";
    await person.click(screen.getByRole("button", { name: question }));
    expect((screen.getByLabelText("Ta question") as HTMLTextAreaElement).value).toBe(question);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("la preuve");
  });
});
