import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsRoot, TabsTrigger } from "@/components/ui/tabs";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";

function BrokenChild({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) {
    throw new Error("SECRET_STACK_DETAIL_DO_NOT_SHOW");
  }
  return <div>Recovered view</div>;
}

describe("U2 Primitives, EmptyState, and ErrorBoundary", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders Button (including asChild), Badge, Switch, Progress, and Skeleton", () => {
    const onSwitch = vi.fn();
    render(
      <div>
        <Button asChild>
          <a href="#ask">Ask link</a>
        </Button>
        <Badge variant="success">High 92%</Badge>
        <Switch aria-label="Include samples" onCheckedChange={onSwitch} />
        <Progress value={60} aria-label="Pipeline progress" />
        <Skeleton data-testid="skel" className="h-4 w-24" />
      </div>
    );

    expect(screen.getByRole("link", { name: "Ask link" })).toBeInTheDocument();
    expect(screen.getByText("High 92%")).toBeInTheDocument();

    const sw = screen.getByRole("switch", { name: "Include samples" });
    fireEvent.click(sw);
    expect(onSwitch).toHaveBeenCalledWith(true);

    expect(
      screen.getByRole("progressbar", { name: "Pipeline progress" })
    ).toHaveAttribute("aria-valuenow", "60");
    expect(screen.getByTestId("skel")).toHaveAttribute("aria-hidden", "true");
  });

  it("supports Tabs, Dialog, Sheet, and Tooltip interactions", () => {
    render(
      <TooltipProvider>
        <Tabs items={[{ id: "a", label: "Tab A" }, { id: "b", label: "Tab B" }]} value="a" onChange={() => undefined} />
        <TabsRoot defaultValue="one">
          <TabsList>
            <TabsTrigger value="one">One</TabsTrigger>
            <TabsTrigger value="two">Two</TabsTrigger>
          </TabsList>
          <TabsContent value="one">Panel one</TabsContent>
          <TabsContent value="two">Panel two</TabsContent>
        </TabsRoot>
        <Dialog>
          <DialogTrigger asChild>
            <Button>Open dialog</Button>
          </DialogTrigger>
          <DialogContent>
            <DialogTitle>Confirm action</DialogTitle>
            <DialogDescription>Check details before continuing.</DialogDescription>
          </DialogContent>
        </Dialog>
        <Sheet>
          <SheetTrigger asChild>
            <Button>Open details</Button>
          </SheetTrigger>
          <SheetContent>
            <SheetHeader>
              <SheetTitle>Query Details</SheetTitle>
              <SheetDescription>Inspect SQL and trust checks.</SheetDescription>
            </SheetHeader>
          </SheetContent>
        </Sheet>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button>Hover me</Button>
          </TooltipTrigger>
          <TooltipContent>Tooltip help</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    );

    fireEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Confirm action");
    fireEvent.click(screen.getByRole("button", { name: "Close" }));

    fireEvent.click(screen.getByRole("button", { name: "Open details" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Query Details");
  });

  it("renders EmptyState and catches errors in ErrorBoundary without leaking stack details", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    let shouldThrow = true;
    const { rerender } = render(
      <div>
        <EmptyState
          title="No metrics yet"
          description="Connect a source to begin."
        />
        <ErrorBoundary>
          <BrokenChild shouldThrow={shouldThrow} />
        </ErrorBoundary>
      </div>
    );

    expect(screen.getByText("No metrics yet")).toBeInTheDocument();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Something went wrong");
    expect(alert).not.toHaveTextContent("SECRET_STACK_DETAIL_DO_NOT_SHOW");

    shouldThrow = false;
    rerender(
      <div>
        <EmptyState
          title="No metrics yet"
          description="Connect a source to begin."
        />
        <ErrorBoundary>
          <BrokenChild shouldThrow={shouldThrow} />
        </ErrorBoundary>
      </div>
    );
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("Recovered view")).toBeInTheDocument();
  });
});
