export interface MarkdownPart {
  kind: "text" | "diagram";
  text: string;
}

const DIAGRAM = /^```mermaid[ \t]*\n([\s\S]*?)^```[ \t]*$/gm;

/** Cut markdown at its ```mermaid blocks. */
export function splitDiagrams(source: string): MarkdownPart[] {
  const parts: MarkdownPart[] = [];
  let at = 0;
  for (const m of source.matchAll(DIAGRAM)) {
    parts.push({ kind: "text", text: source.slice(at, m.index) });
    parts.push({ kind: "diagram", text: m[1] });
    at = m.index + m[0].length;
  }
  parts.push({ kind: "text", text: source.slice(at) });
  return parts.filter((p) => p.text.trim());
}
