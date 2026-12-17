import {
  useEffect,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";
import {
  ArrowRight,
  CheckCircle2,
  Database,
  FileArchive,
  FileSpreadsheet,
  GitBranch,
  Lock,
  Upload,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import {
  isMockModeEnabled,
  listWorkspaceSources,
  type WorkspaceSourceSummary,
} from "@/api/ask";
import {
  listSourceCatalog,
  registerCatalogSource,
  testWorkspaceSource,
  type ServerSourceCatalogItem,
} from "@/api/runtime";
import {
  confirmZipRelationships,
  listDatasets,
  uploadSingleDataset,
  uploadZipDataset,
  type DatasetRecord,
  type DetectedRelationship,
  type ZipUploadResult,
} from "@/api/uploads";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { useToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

type SourceTab = "database" | "files";

interface SelectedFileInfo {
  name: string;
  sizeKb: number;
  type: string;
}

const ACCEPTED_EXTENSIONS = [".csv", ".xlsx", ".xls", ".json", ".zip"];
const MAX_FILE_BYTES = 25 * 1024 * 1024;

const ONBOARDING_STEPS = [
  { step: 1, title: "Connect source", detail: "PostgreSQL or CSV/Excel" },
  { step: 2, title: "Test read-only", detail: "Verify SELECT-only role" },
  { step: 3, title: "Inspect schema", detail: "Review tables & keys" },
  { step: 4, title: "Start asking", detail: "Ask plain-English questions" },
];

export function DataSourcesPage() {
  const navigate = useNavigate();
  const { notify } = useToast();
  const [tab, setTab] = useState<SourceTab>("database");
  const [currentStep, setCurrentStep] = useState<number>(1);

  const [host, setHost] = useState("");
  const [port, setPort] = useState("5432");
  const [dbName, setDbName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [formNotice, setFormNotice] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<SelectedFileInfo | null>(
    null
  );
  const [rawSelectedFile, setRawSelectedFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [zipUploading, setZipUploading] = useState(false);
  const [singleUploading, setSingleUploading] = useState(false);
  const [uploadedDatasets, setUploadedDatasets] = useState<DatasetRecord[]>([]);
  const [workspaceSources, setWorkspaceSources] = useState<WorkspaceSourceSummary[]>([]);
  const [catalogSources, setCatalogSources] = useState<ServerSourceCatalogItem[]>([]);
  const [testingSourceId, setTestingSourceId] = useState<string | null>(null);
  const [registeringCatalogId, setRegisteringCatalogId] = useState<string | null>(null);
  const [zipResult, setZipResult] = useState<ZipUploadResult | null>(null);
  const [reviewedRels, setReviewedRels] = useState<DetectedRelationship[]>([]);
  const [relsSaved, setRelsSaved] = useState(false);
  const [savingRels, setSavingRels] = useState(false);

  const refreshSources = async () => {
    const [srcs, cat] = await Promise.all([
      listWorkspaceSources(),
      isMockModeEnabled() ? Promise.resolve([]) : listSourceCatalog(),
    ]);
    setWorkspaceSources(srcs);
    setCatalogSources(cat);
  };

  useEffect(() => {
    void listDatasets().then((items) => setUploadedDatasets(items));
    void refreshSources();
  }, []);

  const handleTestSource = async (sourceId: string) => {
    setTestingSourceId(sourceId);
    try {
      const res = await testWorkspaceSource(sourceId);
      if (res.ok && res.is_readonly) {
        setCurrentStep(2);
        notify("Read-only connection verified.", "success");
      } else {
        notify(res.reason || "Connection check failed.");
      }
      await refreshSources();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Connection test failed.");
    } finally {
      setTestingSourceId(null);
    }
  };

  const handleRegisterCatalog = async (catalogId: string) => {
    setRegisteringCatalogId(catalogId);
    try {
      await registerCatalogSource(catalogId);
      setCurrentStep(2);
      notify(`Registered server source ${catalogId}.`, "success");
      await refreshSources();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to register source.");
    } finally {
      setRegisteringCatalogId(null);
    }
  };

  const handleDbSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!host.trim() || !dbName.trim() || !username.trim()) {
      setFormNotice("Please enter host, database name, and username.");
      return;
    }
    setCurrentStep(2);
    setFormNotice(
      "Connections are server-configured for security: this deployment accepts only sources declared by the server (see the configured source above), never credentials entered in the browser. Nothing was sent or stored."
    );
    setPassword("");
    notify("No connection was created — pick a server-configured source to start asking.");
  };

  const validateAndSelectFile = (file: File | undefined) => {
    setFileError(null);
    if (!file) {
      return;
    }
    const lower = file.name.toLowerCase();
    const validExt = ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
    if (!validExt) {
      setFileError(
        "Unsupported file type. Upload a .csv, .xlsx, .xls, .json, or .zip file."
      );
      setSelectedFile(null);
      setRawSelectedFile(null);
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setFileError("File exceeds the 25 MB limit.");
      setSelectedFile(null);
      setRawSelectedFile(null);
      return;
    }
    setSelectedFile({
      name: file.name,
      sizeKb: Math.max(1, Math.round(file.size / 1024)),
      type: file.type || "Spreadsheet / CSV / ZIP",
    });
    setRawSelectedFile(file);
    setZipResult(null);
    setRelsSaved(false);
    setCurrentStep(3);
  };

  const handleSingleUpload = async () => {
    if (!rawSelectedFile) return;
    setSingleUploading(true);
    setFileError(null);
    try {
      const record = await uploadSingleDataset(rawSelectedFile);
      setUploadedDatasets((prev) => [record, ...prev.filter((d) => d.id !== record.id)]);
      setCurrentStep(4);
      notify(`Uploaded and analyzed ${record.original_filename}.`, "success");
      navigate(`/datasets/${record.id}`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Dataset upload failed.";
      setFileError(msg);
      notify(msg);
    } finally {
      setSingleUploading(false);
    }
  };

  const handleZipImport = async () => {
    if (!rawSelectedFile) return;
    setZipUploading(true);
    setFileError(null);
    try {
      const result = await uploadZipDataset(rawSelectedFile);
      setZipResult(result);
      setReviewedRels(result.relationships);
      setCurrentStep(4);
      notify(
        `Extracted ${result.files_processed.length} table(s) and detected ${result.relationships.length} relationship(s).`,
        "success"
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "ZIP upload failed.";
      setFileError(msg);
      notify(msg);
    } finally {
      setZipUploading(false);
    }
  };

  const handleToggleRel = (idx: number) => {
    setReviewedRels((prev) =>
      prev.map((rel, i) =>
        i === idx ? { ...rel, confirmed: rel.confirmed === false } : rel
      )
    );
    setRelsSaved(false);
  };

  const handleSaveRelationships = async () => {
    if (!zipResult) return;
    setSavingRels(true);
    try {
      await confirmZipRelationships(zipResult.dataset.id, reviewedRels);
      setRelsSaved(true);
      notify("Dataset relationships confirmed and ready for querying.", "success");
    } catch (err) {
      const msg =
        err instanceof Error ? err.message : "Failed to save relationships.";
      setFileError(msg);
      notify(msg);
    } finally {
      setSavingRels(false);
    }
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    validateAndSelectFile(event.target.files?.[0]);
  };

  const handleDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    validateAndSelectFile(event.dataTransfer.files?.[0]);
  };

  return (
    <PageContainer>
      <PageHeading
        title="Data Sources"
        description="Connect a read-only PostgreSQL database or upload CSV and Excel files for analysis."
      />

      {/* Onboarding steps 1-4 */}
      <ol
        aria-label="Data source onboarding steps"
        className="mb-6 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4"
      >
        {ONBOARDING_STEPS.map((item) => {
          const done = item.step < currentStep;
          const active = item.step === currentStep;
          return (
            <li
              key={item.step}
              className={cn(
                "flex items-center gap-3 rounded-lg border px-3.5 py-3",
                done && "border-success/30 bg-success-soft/60",
                active && "border-primary/40 bg-primary-soft/60",
                !done && !active && "border-border bg-surface"
              )}
            >
              <span
                className={cn(
                  "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-caption font-semibold tabular-nums",
                  done && "bg-success text-on-primary",
                  active && "bg-primary text-on-primary",
                  !done && !active && "bg-surface-2 text-text-muted"
                )}
              >
                {done ? (
                  <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                ) : (
                  item.step
                )}
              </span>
              <div className="min-w-0">
                <div className="text-small font-semibold text-text">
                  {item.title}
                </div>
                <div className="truncate text-caption text-text-muted">
                  {item.detail}
                </div>
              </div>
            </li>
          );
        })}
      </ol>

      {/* Active connection strip */}
      <div className="mb-6 space-y-3">
        {workspaceSources.length > 0 ? (
          workspaceSources.map((src) => (
            <div
              key={src.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-4 py-3.5"
            >
              <div className="flex items-center gap-3">
                <div className="flex h-9 w-9 items-center justify-center rounded-md bg-primary-soft text-primary">
                  <Database className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                </div>
                <div>
                  <div className="text-body font-medium text-text">
                    {src.name}{" "}
                    <span className="text-text-muted">({src.dialect})</span>
                  </div>
                  <div className="text-caption text-text-muted">
                    Status: {src.status} · Read-only role enforced
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Badge variant={src.status === "verified" ? "success" : "neutral"}>
                  {src.status === "verified" ? "Confirmed (read-only)" : src.status}
                </Badge>
                {!isMockModeEnabled() ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={testingSourceId === src.id}
                    onClick={() => void handleTestSource(src.id)}
                  >
                    {testingSourceId === src.id ? "Testing..." : "Test Connection"}
                  </Button>
                ) : null}
                <Button variant="outline" size="sm" onClick={() => navigate("/explorer")}>
                  <span>Inspect Schema</span>
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Button>
              </div>
            </div>
          ))
        ) : (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-4 py-3.5">
            <div className="flex items-center gap-3">
              <div className="flex h-9 w-9 items-center justify-center rounded-md bg-primary-soft text-primary">
                <Database className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
              </div>
              <div>
                <div className="text-body font-medium text-text">
                  No data sources connected yet
                </div>
                <div className="text-caption text-text-muted">
                  Upload a CSV/Excel/ZIP dataset below or register a server-configured source.
                </div>
              </div>
            </div>
            {catalogSources.length > 0 ? (
              <div className="flex flex-wrap items-center gap-2">
                {catalogSources.map((cat) => (
                  <Button
                    key={cat.catalog_id}
                    variant="outline"
                    size="sm"
                    disabled={registeringCatalogId === cat.catalog_id}
                    onClick={() => void handleRegisterCatalog(cat.catalog_id)}
                  >
                    {registeringCatalogId === cat.catalog_id
                      ? `Connecting ${cat.name}...`
                      : `Connect ${cat.name} (${cat.dialect})`}
                  </Button>
                ))}
              </div>
            ) : null}
          </div>
        )}
      </div>

      <Tabs<SourceTab>
        value={tab}
        onChange={setTab}
        ariaLabel="Data source options"
        items={[
          { id: "database", label: "Connect PostgreSQL" },
          { id: "files", label: "Upload CSV / Excel" },
        ]}
      />

      <div className="mt-4">
        {tab === "database" ? (
          <div className="rounded-lg border border-border bg-surface p-5">
            <h2 className="text-h3 font-semibold text-text">
              Connect a PostgreSQL Database
            </h2>
            <p className="mt-1 text-small text-text-muted">
              Use a read-only database user. Passwords are encrypted server-side
              and never displayed or stored in browser state.
            </p>

            <form onSubmit={handleDbSubmit} className="mt-4 space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label htmlFor="db-type" className="text-caption font-medium text-text-muted">
                    Database Type
                  </label>
                  <Input id="db-type" value="PostgreSQL" readOnly />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="db-host" className="text-caption font-medium text-text-muted">
                    Host
                  </label>
                  <Input
                    id="db-host"
                    value={host}
                    onChange={(e) => setHost(e.target.value)}
                    placeholder="db.company.internal"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="db-port" className="text-caption font-medium text-text-muted">
                    Port
                  </label>
                  <Input
                    id="db-port"
                    value={port}
                    onChange={(e) => setPort(e.target.value)}
                    placeholder="5432"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="db-name" className="text-caption font-medium text-text-muted">
                    Database Name
                  </label>
                  <Input
                    id="db-name"
                    value={dbName}
                    onChange={(e) => setDbName(e.target.value)}
                    placeholder="analytics_prod"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="db-user" className="text-caption font-medium text-text-muted">
                    Read-Only Username
                  </label>
                  <Input
                    id="db-user"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder="trustsql_ro"
                  />
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="db-pass" className="text-caption font-medium text-text-muted">
                    Password
                  </label>
                  <Input
                    id="db-pass"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••••••"
                  />
                </div>
              </div>

              {formNotice ? (
                <p role="status" className="text-caption text-text-muted">
                  {formNotice}
                </p>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3">
                <span className="flex items-center gap-1.5 text-caption text-text-muted">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Read-only role enforced</span>
                </span>
                <Button type="submit">Test &amp; Connect</Button>
              </div>
            </form>
          </div>
        ) : (
          <div className="rounded-lg border border-border bg-surface p-5 space-y-4">
            <div>
              <h2 className="text-h3 font-semibold text-text">
                Upload Excel, CSV, JSON, or ZIP Bundle
              </h2>
              <p className="mt-1 text-small text-text-muted">
                Accepted formats: .csv, .xlsx, .xls, .json, or .zip multi-file bundles (up to 25 MB).
              </p>
            </div>

            <label
              htmlFor="file-upload-input"
              onDragOver={(e) => e.preventDefault()}
              onDrop={handleDrop}
              className="flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed border-border bg-surface-2/40 px-6 py-10 text-center transition-colors duration-fast hover:border-primary/40 hover:bg-primary-soft/30"
            >
              <Upload className="mb-2 h-5 w-5 text-primary" aria-hidden="true" />
              <span className="text-body font-medium text-text">
                Drop a CSV or Excel file here (or .zip multi-file bundle), or click to browse
              </span>
              <span className="mt-1 text-caption text-text-muted">
                ZIP bundles are securely extracted, profiled, and connected automatically
              </span>
              <input
                id="file-upload-input"
                type="file"
                accept=".csv,.xlsx,.xls,.json,.zip"
                onChange={handleFileChange}
                className="sr-only"
              />
            </label>

            {fileError ? (
              <p role="alert" className="text-caption font-medium text-danger">
                {fileError}
              </p>
            ) : null}

            {selectedFile ? (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-border bg-surface-2/50 px-4 py-3 text-small">
                <div className="flex items-center gap-2.5">
                  {selectedFile.name.toLowerCase().endsWith(".zip") ? (
                    <FileArchive className="h-4 w-4 text-primary" aria-hidden="true" />
                  ) : (
                    <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
                  )}
                  <div>
                    <div className="font-medium text-text">{selectedFile.name}</div>
                    <div className="text-caption tabular-nums text-text-muted">
                      {selectedFile.sizeKb} KB · {selectedFile.type}
                    </div>
                  </div>
                </div>
                {selectedFile.name.toLowerCase().endsWith(".zip") ? (
                  <Button
                    type="button"
                    size="sm"
                    disabled={zipUploading}
                    onClick={() => void handleZipImport()}
                  >
                    {zipUploading ? "Extracting & Profiling..." : "Extract & Analyze ZIP"}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    size="sm"
                    disabled={singleUploading}
                    onClick={() => void handleSingleUpload()}
                  >
                    {singleUploading ? "Uploading & Analyzing..." : "Upload & Analyze"}
                  </Button>
                )}
              </div>
            ) : null}

            {uploadedDatasets.length > 0 ? (
              <div className="space-y-2 border-t border-border pt-4">
                <h3 className="text-small font-semibold text-text">
                  Uploaded Datasets ({uploadedDatasets.length})
                </h3>
                <ul className="space-y-2">
                  {uploadedDatasets.map((ds) => (
                    <li
                      key={ds.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-surface-2/40 px-3.5 py-2.5 text-caption"
                    >
                      <div>
                        <div className="font-medium text-text">{ds.original_filename}</div>
                        <div className="text-text-muted">
                          {ds.file_type.toUpperCase()} · {ds.row_count.toLocaleString()} rows ·{" "}
                          {ds.status}
                        </div>
                      </div>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => navigate(`/datasets/${ds.id}`)}
                      >
                        View Analytics
                        <ArrowRight className="ml-1 h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {zipResult ? (
              <div className="space-y-4 rounded-lg border border-border bg-surface-2/30 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-body font-semibold text-text">
                      Extracted Tables ({zipResult.files_processed.length})
                    </h3>
                    <p className="text-caption text-text-muted">
                      Unified source ID: <span className="font-mono">{zipResult.source_id}</span>
                    </p>
                  </div>
                  <Badge variant="success">{zipResult.dataset.row_count} total rows</Badge>
                </div>

                <div className="grid gap-2 sm:grid-cols-2">
                  {zipResult.files_processed.map((f) => (
                    <div
                      key={f.table_name}
                      className="rounded-md border border-border bg-surface px-3 py-2 text-caption"
                    >
                      <div className="font-medium text-text">{f.table_name}</div>
                      <div className="text-text-muted">
                        {f.filename} · {f.row_count} rows · {f.column_count} cols
                      </div>
                    </div>
                  ))}
                </div>

                {zipResult.skipped_files.length > 0 ? (
                  <div className="rounded-md border border-warning/30 bg-warning-soft/40 p-3 text-caption">
                    <div className="font-medium text-text">
                      Skipped {zipResult.skipped_files.length} file(s):
                    </div>
                    <ul className="mt-1 list-disc pl-4 text-text-muted">
                      {zipResult.skipped_files.map((s) => (
                        <li key={s.filename}>
                          {s.filename}: {s.reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                <div className="space-y-2 border-t border-border pt-3">
                  <div className="flex items-center gap-2">
                    <GitBranch className="h-4 w-4 text-primary" aria-hidden="true" />
                    <h4 className="text-small font-semibold text-text">
                      Detected Relationships ({reviewedRels.length})
                    </h4>
                  </div>
                  {reviewedRels.length === 0 ? (
                    <p className="text-caption text-text-muted">
                      No relationships detected automatically between tables.
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {reviewedRels.map((rel, idx) => (
                        <li
                          key={`${rel.from_table}.${rel.from_column}-${rel.to_table}.${rel.to_column}`}
                          className="flex items-center justify-between gap-3 rounded-md border border-border bg-surface px-3 py-2 text-caption"
                        >
                          <label className="flex cursor-pointer items-center gap-2">
                            <input
                              type="checkbox"
                              checked={rel.confirmed !== false}
                              onChange={() => handleToggleRel(idx)}
                            />
                            <span className="font-mono text-text">
                              {rel.from_table}.{rel.from_column} → {rel.to_table}.{rel.to_column}
                            </span>
                          </label>
                          <Badge variant="neutral">
                            {Math.round(rel.confidence * 100)}% overlap
                          </Badge>
                        </li>
                      ))}
                    </ul>
                  )}

                  <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
                    <Button
                      type="button"
                      size="sm"
                      disabled={savingRels}
                      onClick={() => void handleSaveRelationships()}
                    >
                      {savingRels ? "Saving..." : "Confirm Relationships"}
                    </Button>
                    {relsSaved ? (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => navigate("/ask")}
                      >
                        Start Asking
                        <ArrowRight className="ml-1 h-3.5 w-3.5" aria-hidden="true" />
                      </Button>
                    ) : null}
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </PageContainer>
  );
}
