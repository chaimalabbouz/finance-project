import { useState } from "react";
import { COMPANIES, REPORT_COUNT, REPORTS, YEARS } from "../lib/corpus";
import { plural } from "../lib/format";
import { useApp } from "../state/app";
import { links } from "../state/route";
import { ExampleCard } from "./ExampleCard";

/** L'accueil sans connexion : à quoi sert le chatbot, un exemple à toucher, et des idées de questions. */
export function GuestHome({ onPick }: { onPick: (question: string) => void }) {
  const { quota } = useApp();
  const [name, setName] = useState(COMPANIES[0]!.name);
  const company = COMPANIES.find((item) => item.name === name)!;

  return (
    <div className="home">
      <div className="home-top">
        <div className="home-intro">
          <h1>
            Une question, une réponse, <mark>la preuve</mark>.
          </h1>
          <p>
            Les grandes entreprises américaines publient leurs comptes dans des rapports de plusieurs centaines de pages. Pose ta
            question en français : je cherche dans ces rapports, je réponds, et je te montre la ligne exacte d’où vient chaque
            chiffre.
          </p>
          <p className="home-scope">
            {COMPANIES.length} entreprises, {REPORT_COUNT} rapports officiels, exercices {YEARS}.
          </p>
        </div>
        <ExampleCard />
      </div>

      <section className="home-companies" aria-labelledby="companies-title">
        <h2 id="companies-title">Sur quelle entreprise as-tu une question ?</h2>
        <div className="company-list" role="group" aria-label="Entreprises">
          {COMPANIES.map((item) => (
            <button key={item.name} type="button" aria-pressed={item.name === name} onClick={() => setName(item.name)}>
              {item.name}
            </button>
          ))}
        </div>
        <ul key={name} className="company-questions" aria-label={`Questions sur ${name}`}>
          {company.questions.map((question) => (
            <li key={question}>
              <button type="button" onClick={() => onPick(question)}>
                {question}
              </button>
            </li>
          ))}
        </ul>
        <p className="home-note">La question se place en bas de la page. Tu peux la modifier avant de l’envoyer.</p>
      </section>

      <section className="home-reports" aria-labelledby="reports-title">
        <h2 id="reports-title">Les rapports que je lis</h2>
        <dl>
          {REPORTS.map((report) => (
            <div key={report.form}>
              <dt>
                <strong>{report.form}</strong> {report.name}
              </dt>
              <dd>{report.text}</dd>
            </div>
          ))}
        </dl>
        <p className="home-account">
          {quota && `Sans compte, tu as ${plural(quota.limit, "question")} par jour. `}
          <a href={links.register}>Crée un compte</a> pour en avoir plus et garder tes discussions.
        </p>
      </section>
    </div>
  );
}
