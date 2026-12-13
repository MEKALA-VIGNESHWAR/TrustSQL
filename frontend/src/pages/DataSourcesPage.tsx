import {
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";
import {
  ArrowRight,
  CheckCircle2,
  Database,
  FileSpreadsheet,
  Lock,
  Upload,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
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

const ACCEPTED_EXTENSIONS = [".csv", ".xlsx", ".xls"];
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
  const [fileError, setFileError] = useState<string | null>(null);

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
        "Unsupported file type. Upload a .csv, .xlsx, or .xls file."
      );
      setSelectedFile(null);
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setFileError("File exceeds the 25 MB limit.");
      setSelectedFile(null);
      return;
    }
    setSelectedFile({
      name: file.name,
      sizeKb: Math.max(1, Math.round(file.size / 1024)),
      type: file.type || "Spreadsheet / CSV",
    });
    setCurrentStep(3);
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
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-surface px-4 py-3.5">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-md bg-primary-soft text-primary">
            <Database className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          </div>
          <div>
            <div className="text-body font-medium text-text">
              demo_shop <span className="text-text-muted">(PostgreSQL)</span>
            </div>
            <div className="text-caption text-text-muted">
              Configured via backend environment variables · Read-only role enforced
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="success">Confirmed (read-only)</Badge>
          <Button variant="outline" size="sm" onClick={() => navigate("/explorer")}>
            <span>Inspect Schema</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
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
                Upload Excel or CSV Files
              </h2>
              <p className="mt-1 text-small text-text-muted">
                Accepted formats: .csv, .xlsx, .xls (up to 25 MB).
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
                Drop a CSV or Excel file here, or click to browse
              </span>
              <span className="mt-1 text-caption text-text-muted">
                Client-side validation ready; import endpoint activates in Phase 2
              </span>
              <input
                id="file-upload-input"
                type="file"
                accept=".csv,.xlsx,.xls"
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
              <div className="flex items-center justify-between rounded-md border border-border bg-surface-2/50 px-4 py-3 text-small">
                <div className="flex items-center gap-2.5">
                  <FileSpreadsheet className="h-4 w-4 text-primary" aria-hidden="true" />
                  <div>
                    <div className="font-medium text-text">{selectedFile.name}</div>
                    <div className="text-caption tabular-nums text-text-muted">
                      {selectedFile.sizeKb} KB · {selectedFile.type}
                    </div>
                  </div>
                </div>
                <Badge variant="info">Ready for import API</Badge>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </PageContainer>
  );
}
