export type AskStatus =
  | "running"
  | "answered"
  | "needs_clarification"
  | "abstained"
  | "blocked"
  | "error"
  | "cancelled";

export type ConfidenceLabel = "high" | "medium" | "low";

export type AskStageId =
  | "understanding"
  | "finding_data"
  | "writing_query"
  | "safety_checks"
  | "running";

export interface AskStageStep {
  id: AskStageId;
  label: string;
}

export const ASK_STAGES: AskStageStep[] = [
  { id: "understanding", label: "Understanding" },
  { id: "finding_data", label: "Finding data" },
  { id: "writing_query", label: "Writing query" },
  { id: "safety_checks", label: "Safety checks" },
  { id: "running", label: "Running" },
];

export type CellValue = string | number | boolean | null;

export interface AskAnswerData {
  columns: string[];
  rows: Array<Record<string, CellValue>>;
  row_count: number;
  truncated: boolean;
}

export type ConfidenceMode =
  | "calibrated_model"
  | "heuristic_fallback"
  | "unavailable";

export interface AskConfidence {
  score: number;
  label: ConfidenceLabel;
  mode?: ConfidenceMode;
}

export interface ConfidenceFactor {
  name: string;
  value: number;
  effect: string;
}

export interface ClarificationOption {
  id: string;
  label: string;
  meaning: string;
  example?: string;
}

export interface AskClarification {
  question_text: string;
  options: ClarificationOption[];
  default_option_id?: string;
}

export interface AskTiming {
  latency_ms: number;
  tokens: number;
  cost_usd: number;
}

export interface AskResponse {
  status: AskStatus;
  query_log_id: string;
  answer: AskAnswerData | null;
  sql: string | null;
  explanation: string[];
  confidence: AskConfidence | null;
  confidence_factors: ConfidenceFactor[];
  assumptions: string[];
  tables_used: string[];
  clarification: AskClarification | null;
  warnings: string[];
  timing: AskTiming | null;
  metric_badge?: {
    name: string;
    version: string;
    approved: boolean;
  } | null;
  chart_hint?: "kpi" | "line" | "bar" | "table";
  semantic_verification?: {
    verified: boolean;
    score: number;
    explanation: string;
    issues?: Array<{
      code: string;
      severity: "error" | "warning";
      message: string;
    }>;
  } | null;
  blocked_reason_class?: string | null;
  current_stage?: AskStageId;
  error_code?: string | null;
  error_message?: string | null;
  is_illustrative?: boolean;
}

export interface AskRequest {
  question: string;
  connection_id: string;
  /** Required by the backend; injected by the API client in live mode. */
  workspace_id?: string;
  /** Optional prior answered query_log_id for conversational follow-up context. */
  parent_query_id?: string;
}

export interface AskClarifyRequest {
  workspace_id?: string;
  query_log_id: string;
  selected_option_id?: string;
  free_text?: string;
  use_default?: boolean;
}

export interface AskThreadItem {
  id: string;
  question: string;
  connection_id: string;
  created_at: string;
  response?: AskResponse;
  is_running?: boolean;
  current_stage?: AskStageId;
  feedback?: "helpful" | "not_right" | null;
  pinned?: boolean;
}

export interface PinnedKpiCard {
  id: string;
  query_log_id: string;
  title: string;
  value: number;
  unit: "currency" | "number" | "percent";
  delta_pct: number;
  sparkline: number[];
  confidence: AskConfidence;
  metric_label: string;
}

export interface AttentionItem {
  id: string;
  kind: "unverified_metric" | "low_confidence" | "freshness";
  title: string;
  description: string;
  action_label: string;
  action_path: string;
}

export interface RecentQuestionItem {
  query_log_id: string;
  question: string;
  status: AskStatus;
  confidence: AskConfidence | null;
  created_at: string;
}

export interface OverviewData {
  is_illustrative: boolean;
  pinned_kpis: PinnedKpiCard[];
  needs_attention: AttentionItem[];
  recent_questions: RecentQuestionItem[];
  overview_summary: OverviewSummary;
}

export interface OverviewSummary {
  connected_sources: number;
  total_tables: number;
  total_records: number;
  uploaded_datasets: number;
}

export interface SchemaColumnMeta {
  name: string;
  type: string;
  nullable: boolean;
  is_pk?: boolean;
  fk_target?: string;
  description?: string;
  sample_values: string[];
}

export interface SchemaTableMeta {
  name: string;
  friendly_name: string;
  row_estimate: number;
  description: string;
  columns: SchemaColumnMeta[];
}

export interface SchemaResponse {
  connection_id: string;
  is_illustrative: boolean;
  tables: SchemaTableMeta[];
}

export interface SemanticVersionEntry {
  version: string;
  updated_at: string;
  updated_by: string;
  sql_expression: string;
  filters: string;
  description: string;
}

export interface SemanticMetric {
  id: string;
  name: string;
  description: string;
  synonyms: string[];
  sql_expression: string;
  filters: string;
  status: "approved" | "ai_draft";
  version: string;
  versions: SemanticVersionEntry[];
}

export interface SemanticDimension {
  id: string;
  name: string;
  column: string;
  join_path: string;
  synonyms: string[];
  status: "approved" | "ai_draft";
}

export interface SemanticJoin {
  id: string;
  left_table: string;
  right_table: string;
  on_clause: string;
  cardinality: "one-to-many" | "many-to-one" | "one-to-one";
  status: "approved" | "ai_draft";
}

export interface SemanticGlossaryTerm {
  id: string;
  term: string;
  definition: string;
  sql_rule: string;
  status: "approved" | "ai_draft";
}

export interface SemanticLayerResponse {
  connection_id: string;
  is_illustrative: boolean;
  metrics: SemanticMetric[];
  dimensions: SemanticDimension[];
  relationships: SemanticJoin[];
  glossary: SemanticGlossaryTerm[];
}

export interface MetricTestResult {
  sql: string;
  row_count: number;
  sample_value: string;
  latency_ms: number;
}

export interface HistoryEntry {
  query_log_id: string;
  question: string;
  final_sql: string | null;
  status: AskStatus;
  confidence: AskConfidence | null;
  latency_ms: number;
  rating: "up" | "down" | null;
  verified: boolean;
  created_at: string;
}

export type EvalDatasetId = "demo_shop_custom" | "bird_dev" | "spider_dev";

export interface EvalAblationPoint {
  config: string;
  accuracy_pct: number;
  confident_wrong_pct: number;
}

export interface EvalFailureCase {
  id: string;
  question: string;
  error_type: string;
  gold_sql: string;
  pred_sql: string;
}

export interface EvalRunSummary {
  id: string;
  name: string;
  dataset: EvalDatasetId;
  started_at: string;
  evaluation_mode?: string;
  is_live_provider?: boolean;
  provider?: string;
  model?: string;
  execution_accuracy: number | null;
  confident_wrong_rate: number | null;
  ece: number | null;
  brier_score: number | null;
  abstain_rate: number | null;
  median_latency_ms: number | null;
  ablation: EvalAblationPoint[];
  failures: EvalFailureCase[];
}
