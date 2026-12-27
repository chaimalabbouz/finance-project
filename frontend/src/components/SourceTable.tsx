import { useEffect, useRef } from "react";
import type { TableLine } from "../api/types";
import type { Cell } from "../lib/citations";

/** Un tableau du document. `cell` désigne la case à surligner : la ligne n, et le montant cells[column]. */
interface Props {
  lines: TableLine[];
  cell: Cell | null;
  /** Faux dans l'accueil : amener la case à l'écran ferait défiler toute la page. */
  reveal?: boolean;
}

export function SourceTable({ lines, cell, reveal = true }: Props) {
  const marked = useRef<HTMLTableCellElement>(null);
  useEffect(() => {
    if (reveal) marked.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [cell?.line, cell?.column, lines, reveal]);

  const rows = lines.map((line) => ({
    ...line,
    // Une ligne « columns » peut arriver en un seul texte : « Year | 2024 | 2023 ».
    cells: line.kind === "columns" ? line.cells.flatMap((text) => text.split(" | ")) : line.cells,
  }));
  const width = Math.max(1, ...rows.map((row) => row.cells.length));
  const firstRow = rows.findIndex((row) => row.kind !== "text");
  const intro = firstRow < 0 ? rows : rows.slice(0, firstRow);
  const body = firstRow < 0 ? [] : rows.slice(firstRow);

  return (
    <div className="source-table">
      {intro.map((row) => (
        <p key={row.n}>{row.cells.join(" ")}</p>
      ))}
      {body.length > 0 && (
        <div className="table-scroll">
          <table>
            <tbody>
              {body.map((row) => {
                if (row.kind === "text") {
                  return (
                    <tr key={row.n} className="table-note">
                      <td colSpan={width}>{row.cells.join(" ")}</td>
                    </tr>
                  );
                }
                const isTarget = row.kind === "row" && row.n === cell?.line;
                return (
                  <tr key={row.n} className={isTarget ? "target" : ""}>
                    {Array.from({ length: width }, (_, index) => {
                      const text = row.cells[index] ?? "";
                      if (row.kind === "columns") {
                        return (
                          <th key={index} scope="col">
                            {text}
                          </th>
                        );
                      }
                      if (index === 0) {
                        return (
                          <th key={index} scope="row">
                            {text}
                          </th>
                        );
                      }
                      const isCell = isTarget && index === cell?.column;
                      return (
                        <td key={index} ref={isCell ? marked : undefined}>
                          {isCell ? <mark>{text}</mark> : text}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
