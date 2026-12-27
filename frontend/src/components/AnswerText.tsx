import type { PhrasingContent, Root } from "mdast";
import { findAndReplace } from "mdast-util-find-and-replace";
import { memo, type ComponentProps } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { CITATION, parseList } from "../lib/citations";
import { Citation, type EvidenceLinks } from "./Citation";

/** Change « [C1, C2] » en deux éléments <cite>, que l'interface dessine comme des numéros. */
function remarkCitations() {
  return (tree: Root) => {
    findAndReplace(tree, [
      CITATION,
      (_: string, list: string) =>
        parseList(list).map(
          ({ raw }) =>
            ({ type: "citation", data: { hName: "cite", hChildren: [{ type: "text", value: raw }] } }) as unknown as PhrasingContent,
        ),
    ]);
  };
}

const PLUGINS: ComponentProps<typeof Markdown>["remarkPlugins"] = [
  // « ~5 % » veut dire « environ » : un seul tilde ne barre pas le texte.
  [remarkGfm, { singleTilde: false }],
  remarkCitations,
];

// Le HTML n'est jamais exécuté. Les liens et les images écrits par le modèle sont retirés :
// une image pourrait envoyer des données ailleurs, et les vrais liens sont dans les preuves.
const FORBIDDEN = ["a", "img"];

export const AnswerText = memo(function AnswerText({ content, links }: { content: string; links: EvidenceLinks }) {
  const components: Components = {
    cite: ({ children }) => <Citation raw={String(children)} links={links} />,
    table: ({ children }) => (
      <div className="table-scroll">
        <table>{children}</table>
      </div>
    ),
  };
  return (
    <div className="prose">
      <Markdown remarkPlugins={PLUGINS} components={components} disallowedElements={FORBIDDEN} unwrapDisallowed>
        {content}
      </Markdown>
    </div>
  );
});
