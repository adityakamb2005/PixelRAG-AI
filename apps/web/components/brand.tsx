import { ScanLine } from "lucide-react";
export function Brand({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className="grid size-8 place-items-center rounded-lg bg-primary text-primary-foreground">
        <ScanLine className="size-5" />
      </span>
      <span className="text-[17px] font-semibold tracking-tight">
        PixelRAG<span className="ml-1 text-primary">{compact ? "" : "AI"}</span>
      </span>
    </div>
  );
}
