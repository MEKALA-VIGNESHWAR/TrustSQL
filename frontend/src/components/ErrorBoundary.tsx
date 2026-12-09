import { Component, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";

interface ErrorBoundaryProps {
  children: ReactNode;
  fallbackTitle?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

/**
 * Catches unexpected React rendering errors and shows a calm recovery UI
 * without exposing raw stack traces.
 */
export class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch() {
    // Intentionally omit stack trace / PII from UI; future telemetry hook goes here.
  }

  private handleReset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          className="mx-auto my-8 max-w-md rounded-lg border border-danger/30 bg-danger-soft p-6 text-center"
        >
          <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-surface text-danger">
            <AlertTriangle
              className="h-5 w-5"
              strokeWidth={1.75}
              aria-hidden="true"
            />
          </div>
          <h2 className="text-lead font-semibold text-text">
            {this.props.fallbackTitle ?? "Something went wrong"}
          </h2>
          <p className="mt-1.5 text-small text-text-muted">
            This view ran into an unexpected display error. Your data and
            backend queries were not affected.
          </p>
          <div className="mt-5 flex justify-center gap-2">
            <Button variant="outline" size="sm" onClick={this.handleReset}>
              <RotateCcw
                className="h-4 w-4"
                strokeWidth={1.75}
                aria-hidden="true"
              />
              <span>Try again</span>
            </Button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
