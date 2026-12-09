import {
  BriefcaseBusiness,
  CheckCircle2,
  CircleDot,
  HelpCircle,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { PageContainer, PageHeading } from "@/components/PageContainer";
import { EmptyState } from "@/components/States";
import { Button } from "@/components/ui/button";

const PROFILE_COLUMNS = [
  {
    title: "Discovered Facts",
    icon: CircleDot,
    status: "Schema",
    statusColor: "text-info",
    description:
      "Direct structural facts read from database tables, keys, and column types.",
  },
  {
    title: "AI-Inferred",
    icon: HelpCircle,
    status: "Unverified",
    statusColor: "text-accent",
    description:
      "Drafted business terminology and candidate metrics awaiting human approval.",
  },
  {
    title: "User-Confirmed",
    icon: CheckCircle2,
    status: "Verified",
    statusColor: "text-success",
    description:
      "Approved definitions and fiscal/currency conventions used in SQL generation.",
  },
];

export function BusinessProfilePage() {
  const navigate = useNavigate();
  return (
    <PageContainer>
      <PageHeading
        title="Business Profile"
        description="Review how TrustSQL understands your business entities, conventions, and verification status."
      />

      {/* Three-column trust pipeline */}
      <div className="grid gap-px overflow-hidden rounded-lg border bg-border md:grid-cols-3">
        {PROFILE_COLUMNS.map((col) => {
          const Icon = col.icon;
          return (
            <div key={col.title} className="bg-card p-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Icon
                    className={`h-4 w-4 ${col.statusColor}`}
                    aria-hidden="true"
                  />
                  <h3 className="text-[13px] font-semibold text-foreground">
                    {col.title}
                  </h3>
                </div>
                <span
                  className={`text-[10px] font-semibold uppercase tracking-wider ${col.statusColor}`}
                >
                  {col.status}
                </span>
              </div>
              <p className="mt-2 text-[12px] leading-relaxed text-muted-foreground">
                {col.description}
              </p>
              <div className="mt-4 rounded-md bg-secondary/40 p-3">
                <span className="text-2xl font-semibold tabular-nums text-muted-foreground/40">
                  0
                </span>
                <span className="ml-1.5 text-[11px] text-muted-foreground">
                  entries
                </span>
              </div>
            </div>
          );
        })}
      </div>

      <div className="mt-5">
        <EmptyState
          icon={
            <BriefcaseBusiness className="h-5 w-5" aria-hidden="true" />
          }
          title="No business profile drafted yet"
          description="Run schema discovery and semantic bootstrap in Phase 3 to populate business entities, date/currency conventions, and suggested metrics."
          action={
            <Button
              variant="outline"
              onClick={() => navigate("/definitions")}
            >
              Open Semantic Layer
            </Button>
          }
        />
      </div>
    </PageContainer>
  );
}
