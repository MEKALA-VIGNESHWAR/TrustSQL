import { useState } from "react";
import { Check, ChevronDown, ChevronRight, Code2, Copy } from "lucide-react";
import { Button } from "@/components/ui/button";

interface SQLViewerProps {
  sql: string;
  defaultOpen?: boolean;
  label?: string;
}

export function SQLViewer({
  sql,
  defaultOpen = false,
  label = "Generated SQL (read-only)",
}: SQLViewerProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="rounded-lg border bg-card">
      <div className="flex items-center justify-between px-3 py-2">
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex items-center gap-2 text-xs font-medium text-foreground hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {open ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          <Code2 className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
          <span>{label}</span>
        </button>

        {open ? (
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
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy</span>
              </>
            )}
          </Button>
        ) : null}
      </div>

      {open ? (
        <pre className="overflow-x-auto border-t bg-secondary/40 p-3 font-mono text-xs leading-relaxed text-foreground">
          <code>{sql}</code>
        </pre>
      ) : null}
    </div>
  );
}
