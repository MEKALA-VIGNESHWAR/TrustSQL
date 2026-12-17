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
  origin: "enforced" | "inferred";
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
