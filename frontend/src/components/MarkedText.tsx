/** Le passage cité, surligné paragraphe par paragraphe : les lignes vides restent blanches. */
export function MarkedText({ text }: { text: string }) {
  return text
    .split(/\n\s*\n/)
    .filter((part) => part.trim())
    .map((part, index) => (
      <p key={index} className="marked">
        <mark>{part.trim()}</mark>
      </p>
    ));
}
