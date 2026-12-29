"use client";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { useMemo } from "react";
import { Mermaid } from "@/components/Mermaid";
import { splitDiagrams } from "@/lib/markdown";

/** Renders model-written markdown; ```mermaid blocks become diagrams. */
export function Markdown({ text }: { text: string }) {
  const parts = useMemo(
    () =>
      splitDiagrams(text).map((p) =>
        p.kind === "diagram"
          ? { diagram: p.text, html: "" }
          : { diagram: null, html: DOMPurify.sanitize(marked.parse(p.text, { async: false })) },
      ),
    [text],
  );
  return (
    <div className="markdown">
      {parts.map((p, i) =>
        p.diagram !== null ? (
          <Mermaid key={i} code={p.diagram} showSource />
        ) : (
          <div key={i} dangerouslySetInnerHTML={{ __html: p.html }} />
        ),
      )}
    </div>
  );
}
