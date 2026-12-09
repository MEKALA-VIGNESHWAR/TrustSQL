import {
  createContext,
  useCallback,
  useContext,
  useState,
  type ReactNode,
} from "react";
import { CheckCircle2, Info } from "lucide-react";
import {
  RadixToastProvider,
  Toast,
  ToastClose,
  ToastTitle,
  ToastViewport,
} from "@/components/ui/toast";

interface ToastItem {
  id: number;
  title: string;
  tone: "info" | "success";
}

interface ToastContextValue {
  notify: (title: string, tone?: "info" | "success") => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: number) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const notify = useCallback(
    (title: string, tone: "info" | "success" = "info") => {
      const id = Date.now() + Math.random();
      setToasts((prev) => [...prev.slice(-2), { id, title, tone }]);
    },
    []
  );

  return (
    <ToastContext.Provider value={{ notify }}>
      <RadixToastProvider duration={3200}>
        {children}
        {toasts.map((toast) => (
          <Toast
            key={toast.id}
            open
            onOpenChange={(open) => {
              if (!open) {
                dismiss(toast.id);
              }
            }}
          >
            <div className="flex items-center gap-2.5">
              {toast.tone === "success" ? (
                <CheckCircle2
                  className="h-4 w-4 shrink-0 text-success"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              ) : (
                <Info
                  className="h-4 w-4 shrink-0 text-info"
                  strokeWidth={1.75}
                  aria-hidden="true"
                />
              )}
              <ToastTitle>{toast.title}</ToastTitle>
            </div>
            <ToastClose />
          </Toast>
        ))}
        <ToastViewport />
      </RadixToastProvider>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return { notify: () => undefined };
  }
  return ctx;
}
