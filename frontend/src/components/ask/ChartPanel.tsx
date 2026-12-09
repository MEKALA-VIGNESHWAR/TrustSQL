import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AskAnswerData } from "@/api/types";
import { Button } from "@/components/ui/button";
import { formatMeasureValue, inferChartSpec } from "@/lib/chartInference";

const CHART_COLORS = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
];

interface ChartPanelProps {
  answer: AskAnswerData;
  onSwitchToTable: () => void;
}

export function ChartPanel({ answer, onSwitchToTable }: ChartPanelProps) {
  const spec = inferChartSpec(answer);

  if (spec.kind === "table_only") {
    return (
      <div className="rounded-md border border-border bg-surface-2/40 p-5 text-center">
        <p className="text-small font-medium text-text">
          {spec.reason ?? "This result is best viewed as a table."}
        </p>
        <p className="sr-only">{spec.summary}</p>
        <Button
          variant="outline"
          size="sm"
          onClick={onSwitchToTable}
          className="mt-3"
        >
          Switch to Table
        </Button>
      </div>
    );
  }

  if (spec.kind === "kpi") {
    const col = spec.measureKeys[0];
    const val = Number(spec.rows[0]?.[col] ?? 0);
    return (
      <div className="rounded-md border border-border bg-surface-2/30 p-5">
        <p className="sr-only">{spec.summary}</p>
        <div className="text-caption font-medium uppercase tracking-wider text-text-muted">
          {col.replace(/_/g, " ")}
        </div>
        <div className="mt-1 text-kpi text-text">
          {formatMeasureValue(col, val)}
        </div>
      </div>
    );
  }

  const xKey = spec.xKey ?? "";

  if (spec.kind === "line") {
    const primaryMeasure = spec.measureKeys[0];
    return (
      <div className="rounded-md border border-border bg-surface p-4">
        <p className="sr-only">{spec.summary}</p>
        <div className="h-[260px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart
              data={spec.rows}
              margin={{ top: 10, right: 16, left: 8, bottom: 4 }}
            >
              <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" vertical={false} />
              <XAxis
                dataKey={xKey}
                tick={{ fill: "var(--text-muted)", fontSize: 12 }}
                axisLine={{ stroke: "var(--border)" }}
                tickLine={false}
              />
              <YAxis
                tickFormatter={(v) => formatMeasureValue(primaryMeasure, Number(v), true)}
                tick={{ fill: "var(--text-muted)", fontSize: 12 }}
                axisLine={false}
                tickLine={false}
                width={64}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: "var(--surface)",
                  borderColor: "var(--border)",
                  borderRadius: "8px",
                  fontSize: "12px",
                  color: "var(--text)",
                }}
                formatter={(value, name) => [
                  formatMeasureValue(String(name), Number(value ?? 0)),
                  String(name),
                ]}
              />
              {spec.measureKeys.length > 1 ? <Legend wrapperStyle={{ fontSize: "12px" }} /> : null}
              {spec.measureKeys.map((key, idx) => (
                <Line
                  key={key}
                  type="monotone"
                  dataKey={key}
                  stroke={CHART_COLORS[idx % CHART_COLORS.length]}
                  strokeWidth={2}
                  dot={{ r: 3 }}
                  activeDot={{ r: 5 }}
                />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      </div>
    );
  }

  // Horizontal sorted bar chart
  const measure = spec.measureKeys[0];
  const chartHeight = Math.max(200, spec.rows.length * 36 + 32);

  return (
    <div className="space-y-2 rounded-md border border-border bg-surface p-4">
      <p className="sr-only">{spec.summary}</p>
      <div style={{ height: `${chartHeight}px` }} className="w-full">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={spec.rows}
            layout="vertical"
            margin={{ top: 4, right: 64, left: 8, bottom: 4 }}
          >
            <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" horizontal={false} />
            <XAxis
              type="number"
              domain={[0, "auto"]}
              tickFormatter={(v) => formatMeasureValue(measure, Number(v), true)}
              tick={{ fill: "var(--text-muted)", fontSize: 12 }}
              axisLine={{ stroke: "var(--border)" }}
              tickLine={false}
            />
            <YAxis
              type="category"
              dataKey={xKey}
              width={130}
              tick={{ fill: "var(--text)", fontSize: 12 }}
              axisLine={false}
              tickLine={false}
            />
            <Tooltip
              contentStyle={{
                backgroundColor: "var(--surface)",
                borderColor: "var(--border)",
                borderRadius: "8px",
                fontSize: "12px",
                color: "var(--text)",
              }}
              formatter={(value) => [
                formatMeasureValue(measure, Number(value ?? 0)),
                measure,
              ]}
            />
            <Bar
              dataKey={measure}
              fill={CHART_COLORS[0]}
              radius={[0, 4, 4, 0]}
              barSize={20}
            >
              <LabelList
                dataKey={measure}
                position="right"
                formatter={(v: unknown) => formatMeasureValue(measure, Number(v ?? 0), true)}
                style={{ fill: "var(--text-muted)", fontSize: "11px" }}
              />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>

      {spec.hasOtherBucket ? (
        <div className="flex items-center justify-between border-t border-border pt-2 text-caption text-text-muted">
          <span>Showing top 10 categories plus Other.</span>
          <button
            type="button"
            onClick={onSwitchToTable}
            className="font-medium text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            View all in Table
          </button>
        </div>
      ) : null}
    </div>
  );
}

export default ChartPanel;
