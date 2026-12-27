const time = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit" });
const longDate = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "long", year: "numeric" });

export function resetText(iso: string, now = new Date()): string {
  const date = new Date(iso);
  const days = dayNumber(date) - dayNumber(now);
  if (days <= 0) return `aujourd’hui à ${time.format(date)}`;
  if (days === 1) return `demain à ${time.format(date)}`;
  return `le ${longDate.format(date)} à ${time.format(date)}`;
}

/** Une date sans heure, comme 2024-11-01. Elle ne doit pas changer de jour avec le fuseau. */
export function plainDate(iso: string): string {
  return longDate.format(new Date(`${iso.slice(0, 10)}T12:00:00`));
}

export function seconds(value: number): string {
  const whole = Math.round(value);
  if (whole >= 60) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  return `${value.toLocaleString("fr-FR", { maximumFractionDigits: value < 10 ? 1 : 0 })} s`;
}

export function plural(count: number, word: string): string {
  return `${count} ${word}${count > 1 ? "s" : ""}`;
}

export function dayGroup(iso: string, now = new Date()): string {
  const days = dayNumber(now) - dayNumber(new Date(iso));
  if (days <= 0) return "Aujourd’hui";
  if (days === 1) return "Hier";
  if (days <= 7) return "7 derniers jours";
  return "Plus ancien";
}

function dayNumber(date: Date): number {
  return Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000);
}

/** Seul un lien https est affiché : l'adresse vient des données. */
export function safeUrl(url: string | null | undefined): string | null {
  return url && /^https:\/\//i.test(url) ? url : null;
}
