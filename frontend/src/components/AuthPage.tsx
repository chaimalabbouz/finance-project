import { useEffect, useRef, useState, type FormEvent } from "react";
import { IS_DEMO } from "../api";
import { ApiError, errorText, hasCode } from "../api/errors";
import { resetText } from "../lib/format";
import { useApp } from "../state/app";
import { go, links } from "../state/route";
import { Brand } from "./Brand";

type FieldName = "display_name" | "email" | "password";
type Problems = Partial<Record<FieldName | "form", string>>;

const MIN = 12;
const MAX = 128;

export function AuthPage({ mode }: { mode: "login" | "register" }) {
  const { api, user, expired, guestMessages } = useApp();
  const isNew = mode === "register";
  const [values, setValues] = useState<Record<FieldName, string>>({ display_name: "", email: "", password: "" });
  const [visible, setVisible] = useState(false);
  const [problems, setProblems] = useState<Problems>({});
  const [busy, setBusy] = useState(false);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (user) go(links.home, true);
  }, [user]);

  const refuse = (found: Problems) => {
    setProblems(found);
    const first = (["display_name", "email", "password"] as const).find((name) => found[name]);
    if (first) form.current?.querySelector<HTMLInputElement>(`[name="${first}"]`)?.focus();
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    const email = values.email.trim();
    const name = values.display_name.trim();
    const found: Problems = {};
    if (isNew && !name) found.display_name = "Écris ton nom.";
    if (!/^\S+@\S+\.\S+$/.test(email)) found.email = "Écris une adresse e-mail complète.";
    if (!values.password) found.password = "Écris ton mot de passe.";
    else if (isNew && values.password.length < MIN) found.password = `Il faut au moins ${MIN} caractères.`;
    else if (values.password.length > MAX) found.password = `Il faut ${MAX} caractères au maximum.`;
    if (Object.keys(found).length > 0) {
      refuse(found);
      return;
    }
    setBusy(true);
    setProblems({});
    try {
      if (isNew) await api.register(email, values.password, name);
      else await api.login(email, values.password);
    } catch (error) {
      setBusy(false);
      refuse(explain(error));
    }
  };

  const field = (name: FieldName, label: string, type: string, autoComplete: string, hint?: string) => {
    const problem = problems[name];
    return (
      <div className="field">
        <label htmlFor={name}>{label}</label>
        <input
          id={name}
          name={name}
          type={type}
          autoComplete={autoComplete}
          value={values[name]}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem || hint ? `${name}-help` : undefined}
          onChange={(event) => setValues({ ...values, [name]: event.target.value })}
        />
        {(problem || hint) && (
          <p id={`${name}-help`} className={problem ? "field-error" : "field-hint"}>
            {problem ?? hint}
          </p>
        )}
      </div>
    );
  };

  return (
    <main className="auth">
      <Brand />
      <h1>{isNew ? "Créer un compte" : "Se connecter"}</h1>
      <p className="auth-intro">
        {expired
          ? "Ta connexion est finie. Reconnecte-toi pour retrouver tes discussions."
          : "Avec un compte, tes discussions sont gardées et tu peux les continuer plus tard."}
      </p>
      {guestMessages.length > 0 && <p className="notice">Ta discussion d’invité ne sera pas gardée.</p>}
      {IS_DEMO && (
        <p className="notice">
          Démonstration : utilise un faux e-mail et un faux mot de passe. Rien ne part de ton navigateur.
        </p>
      )}
      <form ref={form} noValidate onSubmit={(event) => void submit(event)}>
        {isNew && field("display_name", "Nom", "text", "name")}
        {field("email", "E-mail", "email", "email")}
        {field(
          "password",
          "Mot de passe",
          visible ? "text" : "password",
          isNew ? "new-password" : "current-password",
          isNew ? `Au moins ${MIN} caractères. Une phrase marche bien.` : undefined,
        )}
        <label className="check">
          <input type="checkbox" checked={visible} onChange={() => setVisible(!visible)} />
          Afficher le mot de passe
        </label>
        {problems.form && (
          <p className="field-error" role="alert">
            {problems.form}
          </p>
        )}
        <button type="submit" className="button primary wide" disabled={busy}>
          {isNew ? "Créer mon compte" : "Se connecter"}
        </button>
      </form>
      <p className="auth-switch">
        {isNew ? (
          <>
            Tu as déjà un compte ? <a href={links.login}>Se connecter</a>
          </>
        ) : (
          <>
            Pas encore de compte ? <a href={links.register}>Créer un compte</a>
          </>
        )}
      </p>
      <a className="auth-guest" href={links.home}>
        Continuer sans compte
      </a>
    </main>
  );
}

function explain(error: unknown): Problems {
  if (hasCode(error, "email_deja_utilise")) return { email: "Un compte existe déjà avec cet e-mail. Tu peux te connecter." };
  if (error instanceof ApiError) {
    if (error.code === "trop_d_essais" && error.resetsAt) {
      return { form: `${error.message} Tu pourras réessayer ${resetText(error.resetsAt)}.` };
    }
    if (error.field === "email" || error.field === "password" || error.field === "display_name") {
      return { [error.field]: error.message };
    }
  }
  return { form: errorText(error) };
}
