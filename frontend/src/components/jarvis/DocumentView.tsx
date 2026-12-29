"use client";
import { useEffect, useState } from "react";
import { Markdown } from "@/components/Markdown";
import type { JarvisDocument } from "@/lib/jarvisEvents";

interface Props {
  doc: JarvisDocument;
  onClose: () => void;
}

const button = "rounded-md border border-border px-3 py-1.5 text-sm text-fg hover:bg-surface-2";

export function DocumentView({ doc, onClose }: Props) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  useEffect(() => setCopied(false), [doc]);

  const download = () => {
    const url = URL.createObjectURL(new Blob([doc.body], { type: "text/markdown" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${doc.title.replace(/[^\w -]+/g, "").trim() || "document"}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <article aria-label={doc.title} className="mx-auto w-full max-w-2xl">
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
        {typeof navigator !== "undefined" && navigator.clipboard && (
          <button
            type="button"
            className={button}
            onClick={() => void navigator.clipboard.writeText(doc.body).then(() => setCopied(true))}
          >
            {copied ? "Copied" : "Copy"}
          </button>
        )}
        <button type="button" className={button} onClick={download}>
          Download
        </button>
        <button type="button" className={button} onClick={onClose}>
          Close
        </button>
      </div>
      <Markdown text={doc.body} />
    </article>
  );
}
