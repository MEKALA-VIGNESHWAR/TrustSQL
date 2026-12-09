import {
  createContext,
  useCallback,
  useContext,
  useState,
  type ReactNode,
} from "react";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";

export interface DetailsDrawerPayload {
  title: string;
  description?: string;
  content: ReactNode;
}

interface DetailsDrawerContextValue {
  isOpen: boolean;
  openDetails: (payload: DetailsDrawerPayload) => void;
  closeDetails: () => void;
}

const DetailsDrawerContext = createContext<DetailsDrawerContextValue | null>(
  null
);

export function DetailsDrawerProvider({ children }: { children: ReactNode }) {
  const [payload, setPayload] = useState<DetailsDrawerPayload | null>(null);

  const openDetails = useCallback((next: DetailsDrawerPayload) => {
    setPayload(next);
  }, []);

  const closeDetails = useCallback(() => {
    setPayload(null);
  }, []);

  return (
    <DetailsDrawerContext.Provider
      value={{
        isOpen: payload !== null,
        openDetails,
        closeDetails,
      }}
    >
      {children}
      <Sheet
        open={payload !== null}
        onOpenChange={(open) => {
          if (!open) {
            closeDetails();
          }
        }}
      >
        <SheetContent side="right" className="w-full p-0 sm:max-w-[440px]">
          {payload ? (
            <>
              <SheetHeader>
                <SheetTitle>{payload.title}</SheetTitle>
                {payload.description ? (
                  <SheetDescription>{payload.description}</SheetDescription>
                ) : null}
              </SheetHeader>
              <div className="scrollbar-thin flex-1 overflow-y-auto p-5">
                {payload.content}
              </div>
            </>
          ) : null}
        </SheetContent>
      </Sheet>
    </DetailsDrawerContext.Provider>
  );
}

export function useDetailsDrawer(): DetailsDrawerContextValue {
  const ctx = useContext(DetailsDrawerContext);
  if (!ctx) {
    return {
      isOpen: false,
      openDetails: () => undefined,
      closeDetails: () => undefined,
    };
  }
  return ctx;
}
