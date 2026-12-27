import type { ReactNode } from "react";

interface Props {
  title: string;
  text?: string;
  quiet?: boolean;
  children?: ReactNode;
}

export function FullMessage({ title, text, quiet = false, children }: Props) {
  return (
    <main className={`full-message${quiet ? " quiet" : ""}`}>
      <h1>{title}</h1>
      {text && <p>{text}</p>}
      {children}
    </main>
  );
}
