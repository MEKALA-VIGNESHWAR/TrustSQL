import { useEffect, useMemo, useState } from "react";
import {
  Database,
  KeyRound,
  Layers,
  Link2,
  Pencil,
  Search,
  Table2,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import {
  updateSchemaPrivacy,
  updateTableDescription,
  useSchema,
} from "@/api/schema";
import { EmptyState } from "@/components/EmptyState";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { LoadingState } from "@/components/States";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { formatNumber } from "@/lib/format";
import { cn } from "@/lib/utils";

export function DataExplorerPage() {
  const navigate = useNavigate();
  const { notify } = useToast();
  const [sources, setSources] = useState<WorkspaceSourceSummary[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState("demo_shop");

  useEffect(() => {
    if (isMockModeEnabled()) return;
    void listWorkspaceSources().then((items) => {
      setSources(items);
      if (items.length > 0) {
        setSelectedSourceId((prev) =>
          items.some((s) => s.id === prev) ? prev : items[0].id
        );
      }
    });
  }, []);

  const schemaQuery = useSchema(selectedSourceId);
  const activeSource = sources.find((s) => s.id === selectedSourceId) ?? sources[0];
  const activeSourceLabel = activeSource?.name ?? "demo_shop";

  const [search, setSearch] = useState("");
  const [selectedTableName, setSelectedTableName] = useState<string>("");
  const [showSamples, setShowSamples] = useState(true);
  const [descriptions, setDescriptions] = useState<Record<string, string>>({});
  const [editingTable, setEditingTable] = useState(false);
  const [draftDescription, setDraftDescription] = useState("");

  const tables = useMemo(
    () => schemaQuery.data?.tables ?? [],
    [schemaQuery.data?.tables]
  );

  const filteredTables = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) {
      return tables;
    }
    return tables.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        t.friendly_name.toLowerCase().includes(q)
    );
  }, [tables, search]);

  const activeTable =
    filteredTables.find((t) => t.name === selectedTableName) ??
    filteredTables[0] ??
    null;

  const activeDescription = activeTable
    ? descriptions[activeTable.name] ?? activeTable.description
    : "";

  return (
    <PageContainer fluid>
      <PageHeading
        title="Data Explorer"
        description="Browse discovered tables, column types, primary/foreign keys, and sample values."
        actions={
          <div className="flex items-center gap-2">
            {schemaQuery.data?.is_illustrative ? (
              <Badge variant="info">Illustrative data</Badge>
            ) : null}
            {sources.length > 1 ? (
              <select
                aria-label="Select data source"
                value={selectedSourceId}
                onChange={(e) => {
                  setSelectedSourceId(e.target.value);
                  setSelectedTableName("");
                }}
                className="h-8 rounded-md border border-border bg-surface px-2.5 text-caption text-text"
              >
                {sources.map((src) => (
                  <option key={src.id} value={src.id}>
                    {src.name} ({src.dialect})
                  </option>
                ))}
              </select>
            ) : (
              <Badge variant="neutral" className="font-mono">
                <Database className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                <span>{activeSourceLabel}</span>
              </Badge>
            )}
          </div>
        }
      />

      {schemaQuery.isLoading ? (
        <LoadingState label="Loading schema metadata..." className="mb-4" />
      ) : null}

      <div className="grid gap-px overflow-hidden rounded-lg border border-border bg-border lg:grid-cols-[280px_1fr]">
        {/* Left panel: searchable table list */}
        <div className="flex flex-col bg-surface p-3">
          <div className="flex items-center justify-between pb-2.5">
            <span className="flex items-center gap-1.5 text-caption font-semibold uppercase tracking-wider text-text-muted">
              <Table2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Tables ({tables.length})</span>
            </span>
          </div>
          <div className="relative">
            <Search
              className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-text-muted"
              aria-hidden="true"
            />
            <Input
              aria-label="Filter tables"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search tables..."
              className="pl-8"
            />
          </div>

          <div className="mt-3 flex-1 space-y-1">
            {tables.length === 0 ? (
              <p className="px-1 text-caption leading-relaxed text-text-muted">
                No schema metadata loaded yet. Introspection connects via{" "}
                <span className="font-mono">GET /api/schema/&#123;id&#125;</span>.
              </p>
            ) : filteredTables.length === 0 ? (
              <p className="px-1 text-caption text-text-muted">
                No tables match &ldquo;{search}&rdquo;.
              </p>
            ) : (
              filteredTables.map((table) => {
                const selected = activeTable?.name === table.name;
                return (
                  <button
                    key={table.name}
                    type="button"
                    onClick={() => {
                      setSelectedTableName(table.name);
                      setEditingTable(false);
                    }}
                    className={cn(
                      "flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left text-small transition-colors duration-fast focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                      selected
                        ? "bg-primary-soft text-primary font-medium"
                        : "text-text hover:bg-surface-2"
                    )}
                  >
                    <div className="min-w-0">
                      <div className="truncate font-mono text-caption">
                        {table.name}
                      </div>
                      <div className="truncate text-caption text-text-muted">
                        {table.friendly_name}
                      </div>
                    </div>
                    <span className="ml-2 shrink-0 text-caption tabular-nums text-text-muted">
                      {formatNumber(table.row_estimate)}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Right panel: detail inspector */}
        <div className="bg-surface p-5">
          {!activeTable ? (
            <div className="flex min-h-[300px] items-center justify-center">
              <EmptyState
                icon={<Layers className="h-5 w-5" aria-hidden="true" />}
                title="Schema explorer awaiting introspection"
                description="Once schema ingestion is enabled, you can inspect columns, keys, relationships, and sample rows here without writing SQL."
                action={
                  <Button
                    variant="outline"
                    onClick={() => navigate("/sources")}
                  >
                    View Data Sources
                  </Button>
                }
              />
            </div>
          ) : (
            <div className="space-y-5">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border pb-4">
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-h2 font-semibold text-text">
                      {activeTable.friendly_name}
                    </h2>
                    <Badge variant="neutral" className="font-mono">
                      {activeTable.name}
                    </Badge>
                  </div>

                  {editingTable ? (
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <Input
                        aria-label="Table description"
                        value={draftDescription}
                        onChange={(e) => setDraftDescription(e.target.value)}
                        className="max-w-md"
                      />
                      <Button
                        size="sm"
                        onClick={async () => {
                          const nextDesc = draftDescription.trim();
                          try {
                            await updateTableDescription(
                              selectedSourceId,
                              activeTable.name,
                              nextDesc
                            );
                            setDescriptions((prev) => ({
                              ...prev,
                              [activeTable.name]: nextDesc,
                            }));
                            setEditingTable(false);
                            notify("Table description saved.", "success");
                          } catch (err) {
                            notify(
                              err instanceof Error
                                ? err.message
                                : "Failed to save table description."
                            );
                          }
                        }}
                      >
                        Save
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setEditingTable(false)}
                      >
                        Cancel
                      </Button>
                    </div>
                  ) : (
                    <div className="mt-1 flex items-center gap-2">
                      <p className="text-small text-text-muted">
                        {activeDescription}
                      </p>
                      <button
                        type="button"
                        aria-label="Edit table description"
                        onClick={() => {
                          setDraftDescription(activeDescription);
                          setEditingTable(true);
                        }}
                        className="rounded p-1 text-text-muted hover:bg-surface-2 hover:text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                      >
                        <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2 text-caption text-text-muted">
                  <label htmlFor="show-samples-switch">Sample values</label>
                  <Switch
                    id="show-samples-switch"
                    checked={showSamples}
                    onCheckedChange={async (checked) => {
                      setShowSamples(checked);
                      if (isMockModeEnabled()) return;
                      try {
                        await updateSchemaPrivacy(selectedSourceId, checked);
                        await schemaQuery.refetch();
                      } catch (err) {
                        setShowSamples(!checked);
                        notify(
                          err instanceof Error
                            ? err.message
                            : "Failed to update sample privacy."
                        );
                      }
                    }}
                  />
                </div>
              </div>

              {/* Columns table */}
              <div className="overflow-x-auto rounded-md border border-border">
                <table className="w-full border-collapse text-left text-small">
                  <caption className="sr-only">
                    Columns in {activeTable.name}
                  </caption>
                  <thead>
                    <tr className="border-b border-border bg-surface-2 text-caption font-semibold text-text-muted">
                      <th scope="col" className="px-3 py-2">Column</th>
                      <th scope="col" className="px-3 py-2">Type</th>
                      <th scope="col" className="px-3 py-2">Keys</th>
                      <th scope="col" className="px-3 py-2">Description</th>
                      {showSamples ? (
                        <th scope="col" className="px-3 py-2">Sample values</th>
                      ) : null}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {activeTable.columns.map((col) => (
                      <tr key={col.name} className="hover:bg-surface-2/40">
                        <td className="px-3 py-2 font-mono text-caption font-medium text-text">
                          {col.name}
                        </td>
                        <td className="px-3 py-2 font-mono text-caption text-text-muted">
                          {col.type}
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex flex-wrap gap-1">
                            {col.is_pk ? (
                              <Badge variant="primary">
                                <KeyRound className="h-3 w-3" aria-hidden="true" />
                                <span>PK</span>
                              </Badge>
                            ) : null}
                            {col.fk_target ? (
                              <Badge variant="info" className="font-mono">
                                <Link2 className="h-3 w-3" aria-hidden="true" />
                                <span>{col.fk_target}</span>
                              </Badge>
                            ) : null}
                            {!col.is_pk && !col.fk_target ? (
                              <span className="text-caption text-text-muted">
                                {col.nullable ? "nullable" : "required"}
                              </span>
                            ) : null}
                          </div>
                        </td>
                        <td className="px-3 py-2 text-caption text-text-muted">
                          {col.description ?? "—"}
                        </td>
                        {showSamples ? (
                          <td className="px-3 py-2 font-mono text-caption text-text-muted">
                            {col.sample_values.join(", ")}
                          </td>
                        ) : null}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </PageContainer>
  );
}
