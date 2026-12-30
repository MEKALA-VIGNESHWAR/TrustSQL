import { authHeaders, isMockModeEnabled, resolveWorkspaceId } from "@/api/ask";

export interface ZipFileSummary {
  filename: string;
  table_name: string;
  file_type: "csv" | "xlsx" | "json";
  row_count: number;
  column_count: number;
  warnings: string[];
}

export interface ZipSkippedFile {
  filename: string;
  reason: string;
}

export interface DetectedRelationship {
  from_table: string;
  from_column: string;
  to_table: string;
  to_column: string;
  origin: "enforced" | "user_confirmed" | "inferred";
  confidence: number;
  confirmed?: boolean;
}

export interface ZipUploadResult {
  dataset: {
    id: string;
    original_filename: string;
    file_type: string;
    table_name: string;
    row_count: number;
  };
  source_id: string;
  files_processed: ZipFileSummary[];
  skipped_files: ZipSkippedFile[];
  relationships: DetectedRelationship[];
}

export async function uploadZipDataset(file: File): Promise<ZipUploadResult> {
  if (isMockModeEnabled()) {
    return {
      dataset: {
        id: "mock_zip_1",
        original_filename: file.name,
        file_type: "zip",
        table_name: "customers,orders",
        row_count: 150,
      },
      source_id: "demo_shop",
      files_processed: [
        {
          filename: "customers.csv",
          table_name: "customers",
          file_type: "csv",
          row_count: 50,
          column_count: 4,
          warnings: [],
        },
        {
          filename: "orders.xlsx",
          table_name: "orders",
          file_type: "xlsx",
          row_count: 100,
          column_count: 5,
          warnings: [],
        },
      ],
      skipped_files: [],
      relationships: [
        {
          from_table: "orders",
          from_column: "cust_id",
          to_table: "customers",
          to_column: "cust_id",
          origin: "inferred",
          confidence: 0.98,
          confirmed: true,
        },
      ],
    };
  }

  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found. Please sign in or create a workspace first.");
  }

  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/upload-zip`,
    {
      method: "POST",
      headers: authHeaders(),
      body: formData,
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `ZIP upload failed (${res.status}).`);
  }
  const data = (await res.json()) as ZipUploadResult;
  return {
    ...data,
    relationships: (data.relationships ?? []).map((r) => ({ ...r, confirmed: true })),
  };
}

export interface UploadColumnProfile {
  name: string;
  original_name: string;
  inferred_type: string;
  null_count: number;
  null_pct: number;
  converted_type?: string;
  conversion_failures?: number;
  date_ambiguous?: boolean;
}

export interface DatasetQualityProfile {
  row_count: number;
  duplicate_rows: number;
  columns: UploadColumnProfile[];
  detected_encoding?: string;
  detected_delimiter?: string;
  warnings?: string[];
}

export interface DatasetTableColumnInfo {
  name: string;
  data_type: string;
  nullable: boolean;
  is_primary_key: boolean;
  null_pct: number;
  unique_pct: number;
  column_role?: string;
}

export interface DatasetTableProfile {
  name: string;
  schema_name: string;
  row_count: number;
  table_role?: string;
  description?: string;
  columns: DatasetTableColumnInfo[];
}

export interface DatasetRecord {
  id: string;
  workspace_id: string;
  original_filename: string;
  file_type: "csv" | "xlsx" | "json" | "zip";
  table_name: string;
  source_id: string | null;
  status: string;
  file_size_bytes: number;
  row_count: number;
  profile?: DatasetQualityProfile | null;
  created_at: string;
}

export interface HistogramBin {
  label: string;
  low: number;
  high: number;
  count: number;
}

export interface NumericColumnStats {
  column: string;
  count: number;
  min: number | null;
  max: number | null;
  mean: number | null;
  median: number | null;
  std: number | null;
  q1: number | null;
  q3: number | null;
  outlier_count: number;
  histogram: HistogramBin[];
}

export interface CategoryFrequency {
  value: string;
  count: number;
  pct: number;
}

export interface CategoricalColumnStats {
  column: string;
  unique_count: number;
  top_values: CategoryFrequency[];
}

export interface CorrelationMatrix {
  columns: string[];
  matrix: number[][];
}

export interface DatasetColumnOverview {
  name: string;
  original_name: string;
  data_type: string;
  null_count: number;
  null_pct: number;
  unique_count: number;
  unique_pct: number;
}

export interface DatasetAnalytics {
  file_name: string;
  file_size_bytes: number;
  row_count: number;
  column_count: number;
  duplicate_rows: number;
  total_null_cells: number;
  chunked_streaming: boolean;
  columns: DatasetColumnOverview[];
  numeric_stats: NumericColumnStats[];
  categorical_stats: CategoricalColumnStats[];
  correlation: CorrelationMatrix | null;
  computed_at: string;
}

export interface DatasetPreviewResponse {
  dataset_id: string;
  columns: string[];
  rows: Array<Record<string, unknown>>;
  total_rows: number;
  page: number;
  page_size: number;
}

export interface DatasetDetailResponse {
  dataset: DatasetRecord;
  analytics: DatasetAnalytics | null;
  preview: DatasetPreviewResponse | null;
  tables?: DatasetTableProfile[];
  relationships?: DetectedRelationship[];
}

export async function listDatasets(): Promise<DatasetRecord[]> {
  if (isMockModeEnabled()) {
    return [];
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    return [];
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    return [];
  }
  return (await res.json()) as DatasetRecord[];
}

export async function uploadSingleDataset(file: File): Promise<DatasetRecord> {
  if (isMockModeEnabled()) {
    return {
      id: "mock_ds_1",
      workspace_id: "mock_ws",
      original_filename: file.name,
      file_type: "csv",
      table_name: "uploaded_csv",
      source_id: null,
      status: "analyzed",
      file_size_bytes: file.size,
      row_count: 10,
      created_at: new Date().toISOString(),
    };
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found. Please sign in or create a workspace first.");
  }
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/upload`,
    {
      method: "POST",
      headers: authHeaders(),
      body: formData,
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Dataset upload failed (${res.status}).`);
  }
  const uploaded = (await res.json()) as DatasetRecord;

  const importRes = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(uploaded.id)}/import`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...authHeaders(),
      },
      body: JSON.stringify({}),
    }
  );
  if (importRes.ok) {
    return (await importRes.json()) as DatasetRecord;
  }
  return uploaded;
}

export async function getDatasetDetail(
  datasetId: string
): Promise<DatasetDetailResponse> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to load dataset (${res.status}).`);
  }
  return (await res.json()) as DatasetDetailResponse;
}

export async function refreshDatasetAnalytics(
  datasetId: string
): Promise<DatasetAnalytics> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}/analytics/refresh`,
    {
      method: "POST",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Refresh failed (${res.status}).`);
  }
  return (await res.json()) as DatasetAnalytics;
}

export async function getDatasetPreview(
  datasetId: string,
  search: string,
  page: number,
  pageSize = 25,
  tableName = ""
): Promise<DatasetPreviewResponse> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const params = new URLSearchParams({
    search,
    page: String(page),
    page_size: String(pageSize),
  });
  if (tableName.trim()) {
    params.set("table_name", tableName.trim());
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}/preview?${params.toString()}`,
    { headers: authHeaders() }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Preview failed (${res.status}).`);
  }
  return (await res.json()) as DatasetPreviewResponse;
}

export async function renameDatasetTable(
  datasetId: string,
  tableName: string,
  newName: string
): Promise<DatasetDetailResponse> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}/tables/${encodeURIComponent(tableName)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ new_name: newName }),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to rename table (${res.status}).`);
  }
  return (await res.json()) as DatasetDetailResponse;
}

export async function reuploadDataset(
  datasetId: string,
  file: File
): Promise<DatasetRecord> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}/reupload`,
    {
      method: "PUT",
      headers: authHeaders(),
      body: formData,
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Re-upload failed (${res.status}).`);
  }
  return (await res.json()) as DatasetRecord;
}

export async function deleteDataset(datasetId: string): Promise<void> {
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }
  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}`,
    {
      method: "DELETE",
      headers: authHeaders(),
    }
  );
  if (!res.ok) {
    throw new Error(`Failed to delete dataset (${res.status}).`);
  }
}

export async function confirmZipRelationships(
  datasetId: string,
  relationships: DetectedRelationship[]
): Promise<DetectedRelationship[]> {
  if (isMockModeEnabled()) {
    return relationships.filter((r) => r.confirmed !== false);
  }
  const workspaceId = await resolveWorkspaceId();
  if (!workspaceId) {
    throw new Error("No active workspace found.");
  }

  const res = await fetch(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/datasets/${encodeURIComponent(datasetId)}/relationships`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({
        relationships: relationships.map((r) => ({
          from_table: r.from_table,
          from_column: r.from_column,
          to_table: r.to_table,
          to_column: r.to_column,
          cardinality: "many_to_one",
          confirmed: r.confirmed !== false,
        })),
      }),
    }
  );
  if (!res.ok) {
    const errBody = (await res.json().catch(() => ({}))) as { message?: string };
    throw new Error(errBody.message || `Failed to confirm relationships (${res.status}).`);
  }
  return (await res.json()) as DetectedRelationship[];
}
