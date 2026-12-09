import { useEffect, useRef, useState } from "react";
import { sql as sqlLang } from "@codemirror/lang-sql";
import { EditorState } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import "@fontsource/jetbrains-mono/latin-400.css";
import { Check, Copy, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";

interface SqlViewerProps {
  sql: string;
  label?: string;
}

/** Lightweight SQL clause formatter for read-only display */
export function formatSqlText(raw: string): string {
  const keywords = [
    "SELECT",
    "FROM",
    "LEFT JOIN",
    "RIGHT JOIN",
    "INNER JOIN",
    "JOIN",
    "WHERE",
    "GROUP BY",
    "HAVING",
    "ORDER BY",
    "LIMIT",
  ];
  let out = raw.replace(/\s+/g, " ").trim();
  for (const kw of keywords) {
    out = out.replace(new RegExp(`\\s+${kw}\\b`, "gi"), `\n${kw}`);
  }
  return out;
}

export function SqlViewer({
  sql,
  label = "Executed SQL (read-only)",
}: SqlViewerProps) {
  const [displaySql, setDisplaySql] = useState(sql);
  const [copied, setCopied] = useState(false);
  const [editorReady, setEditorReady] = useState(false);
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setDisplaySql(sql);
  }, [sql]);

  useEffect(() => {
    const container = hostRef.current;
    if (!container) {
      return;
    }

    let view: EditorView | undefined;
    try {
      const state = EditorState.create({
        doc: displaySql,
        extensions: [
          sqlLang(),
          EditorView.editable.of(false),
          EditorState.readOnly.of(true),
          EditorView.contentAttributes.of({
            "aria-label": `${label} SQL query`,
          }),
          EditorView.lineWrapping,
          EditorView.theme({
            "&": {
              fontSize: "12px",
              fontFamily: '"JetBrains Mono", ui-monospace, monospace',
              backgroundColor: "transparent",
              color: "var(--text)",
            },
            ".cm-content": {
              padding: "12px",
            },
            ".cm-gutters": {
              display: "none",
            },
            "&.cm-focused": {
              outline: "none",
            },
          }),
        ],
      });
      container.innerHTML = "";
      view = new EditorView({ state, parent: container });
      setEditorReady(true);
    } catch {
      setEditorReady(false);
    }

    return () => {
      view?.destroy();
    };
  }, [displaySql, label]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(displaySql);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="rounded-md border border-border bg-surface">
      <div className="flex items-center justify-between border-b border-border bg-surface-2/60 px-3 py-2">
        <span className="text-caption font-medium text-text-muted">{label}</span>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => setDisplaySql((prev) => formatSqlText(prev))}
            aria-label="Format SQL"
          >
            <Wand2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            <span>Format</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => void handleCopy()}
            aria-label="Copy SQL"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-success" aria-hidden="true" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                <span>Copy</span>
              </>
            )}
          </Button>
        </div>
      </div>

      <div className="overflow-x-auto">
        <div ref={hostRef} />
        {!editorReady ? (
          <pre className="p-3 font-mono text-caption leading-relaxed text-text">
            <code>{displaySql}</code>
          </pre>
        ) : null}
      </div>
    </div>
  );
}

export default SqlViewer;
