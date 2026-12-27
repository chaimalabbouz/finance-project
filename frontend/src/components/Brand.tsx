import { APP_NAME } from "../App";
import { links } from "../state/route";

export function Brand() {
  return (
    <a className="brand" href={links.home}>
      <svg viewBox="0 0 32 32" aria-hidden="true">
        <rect width="32" height="32" rx="7" className="brand-tile" />
        <rect x="19" y="13.4" width="6" height="5.2" rx="1" className="brand-mark" />
        <path d="M8 10h16M8 16h9M8 22h13" className="brand-lines" />
      </svg>
      {APP_NAME}
    </a>
  );
}
