import { BarChart3, Lightbulb, TrendingUp } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState } from "@/components/States";
import { Button } from "@/components/ui/button";

export function InsightsPage() {
  const navigate = useNavigate();
  return (
    <PageContainer>
      <PageHeading
        title="Insights"
        description="Verified revenue, product, and category findings backed by executed queries."
      />

      {/* Two-column editorial layout placeholder */}
      <div className="grid gap-5 lg:grid-cols-5">
        <div className="lg:col-span-3">
          {/* Large chart placeholder */}
          <div className="flex h-[240px] items-center justify-center rounded-lg border bg-card">
            <div className="text-center">
              <BarChart3
                className="mx-auto h-8 w-8 text-muted-foreground/30"
                aria-hidden="true"
              />
              <p className="mt-2 text-[12px] text-muted-foreground">
                Charts render once verified queries return data
              </p>
            </div>
          </div>
        </div>

        <div className="space-y-3 lg:col-span-2">
          {/* Observation slots */}
          {["Revenue trend", "Top products", "Anomalies"].map((label) => (
            <div
              key={label}
              className="rounded-lg border bg-card p-4"
            >
              <div className="flex items-center gap-2">
                <TrendingUp
                  className="h-3.5 w-3.5 text-muted-foreground/40"
                  aria-hidden="true"
                />
                <span className="text-[12px] font-medium text-muted-foreground">
                  {label}
                </span>
              </div>
              <p className="mt-1.5 text-[11px] text-muted-foreground/60">
                No data available yet
              </p>
            </div>
          ))}
        </div>
      </div>

      <div className="mt-5">
        <EmptyState
          icon={<Lightbulb className="h-5 w-5" aria-hidden="true" />}
          title="No verified insights generated yet"
          description="TrustSQL never fabricates trends or anomaly charts. Ask questions in Ask TrustSQL or connect a populated semantic layer to generate evidence-backed insights."
          action={
            <>
              <Button onClick={() => navigate("/ask")}>
                Ask TrustSQL
              </Button>
              <Button
                variant="outline"
                onClick={() => navigate("/sources")}
              >
                Data Sources
              </Button>
            </>
          }
        />
      </div>
    </PageContainer>
  );
}
