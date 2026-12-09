import { useMemo, useRef, useState } from "react";
import { flexRender, type SortingState } from "@tanstack/react-table";
import {
  getCoreRowModel,
  getSortedRowModel,
  useLegacyTable,
  type LegacyColumnDef,
} from "@tanstack/react-table/legacy";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import type { AskAnswerData, CellValue } from "@/api/types";
import { formatMeasureValue } from "@/lib/chartInference";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

interface ResultTableProps {
  answer: AskAnswerData;
  caption: string;
}

const VIRTUALIZE_THRESHOLD = 100;

export function ResultTable({ answer, caption }: ResultTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  const columns = useMemo<LegacyColumnDef<Record<string, CellValue>>[]>(
    () =>
      answer.columns.map((col) => ({
        id: col,
        accessorFn: (row) => row[col],
        header: col,
        cell: (info) => {
          const val = info.getValue() as CellValue;
          if (val === null || val === undefined) {
            return "—";
          }
          if (typeof val === "number") {
            return formatMeasureValue(col, val);
          }
          return String(val);
        },
      })),
    [answer.columns]
  );

  const table = useLegacyTable({
    data: answer.rows,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  const rows = table.getRowModel().rows;
  const shouldVirtualize = rows.length > VIRTUALIZE_THRESHOLD;

  const rowVirtualizer = useVirtualizer({
    count: shouldVirtualize ? rows.length : 0,
    getScrollElement: () => scrollContainerRef.current,
    estimateSize: () => 37,
    overscan: 12,
  });

  const virtualItems = shouldVirtualize ? rowVirtualizer.getVirtualItems() : [];
  const totalSize = shouldVirtualize ? rowVirtualizer.getTotalSize() : 0;
  const paddingTop = virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom =
    virtualItems.length > 0
      ? totalSize - virtualItems[virtualItems.length - 1].end
      : 0;

  return (
    <div className="space-y-1.5">
      <div
        ref={scrollContainerRef}
        className={cn(
          "scrollbar-thin overflow-x-auto rounded-md border border-border bg-surface",
          shouldVirtualize && "max-h-[420px] overflow-y-auto"
        )}
      >
        <table className="w-full border-collapse text-left text-small">
          <caption className="sr-only">{caption}</caption>
          <thead className="sticky top-0 z-10 border-b border-border bg-surface-2">
            {table.getHeaderGroups().map((headerGroup) => (
              <tr key={headerGroup.id}>
                {headerGroup.headers.map((header) => {
                  const sorted = header.column.getIsSorted();
                  return (
                    <th
                      key={header.id}
                      scope="col"
                      aria-sort={
                        sorted === "asc"
                          ? "ascending"
                          : sorted === "desc"
                          ? "descending"
                          : "none"
                      }
                      className="whitespace-nowrap px-3 py-2 text-caption font-semibold text-text-muted"
                    >
                      <button
                        type="button"
                        onClick={header.column.getToggleSortingHandler()}
                        className="inline-flex items-center gap-1 rounded hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <span>
                          {flexRender(
                            header.column.columnDef.header,
                            header.getContext()
                          )}
                        </span>
                        {sorted === "asc" ? (
                          <ArrowUp className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        ) : sorted === "desc" ? (
                          <ArrowDown className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                        ) : (
                          <ArrowUpDown className="h-3 w-3 opacity-50" aria-hidden="true" />
                        )}
                      </button>
                    </th>
                  );
                })}
              </tr>
            ))}
          </thead>
          <tbody className="divide-y divide-border">
            {shouldVirtualize && paddingTop > 0 ? (
              <tr aria-hidden="true">
                <td colSpan={answer.columns.length} style={{ height: `${paddingTop}px` }} />
              </tr>
            ) : null}

            {(shouldVirtualize
              ? virtualItems.map((vi) => rows[vi.index])
              : rows
            ).map((row) => (
              <tr key={row.id} className="hover:bg-surface-2/40">
                {row.getVisibleCells().map((cell) => {
                  const raw = cell.getValue();
                  const isNum = typeof raw === "number";
                  return (
                    <td
                      key={cell.id}
                      className={cn(
                        "whitespace-nowrap px-3 py-2 text-text",
                        isNum && "tabular-nums font-medium"
                      )}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  );
                })}
              </tr>
            ))}

            {shouldVirtualize && paddingBottom > 0 ? (
              <tr aria-hidden="true">
                <td colSpan={answer.columns.length} style={{ height: `${paddingBottom}px` }} />
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>

      {answer.truncated || answer.row_count >= 1000 ? (
        <p className="text-caption tabular-nums text-text-muted">
          Showing first 1,000 of {formatNumber(answer.row_count)} rows
        </p>
      ) : null}
    </div>
  );
}
