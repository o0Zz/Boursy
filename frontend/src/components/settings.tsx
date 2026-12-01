import type { ReactNode } from "react";
import { CheckCircle2, XCircle } from "lucide-react";
import { Badge, Card } from "./ui";

export function Section({ icon, title, subtitle, children }: { icon: ReactNode; title: string; subtitle?: string; children: ReactNode }) {
  return (
    <Card>
      <div className="mb-4">
        <h2 className="flex items-center gap-2 text-base font-semibold text-white">
          <span className="text-emerald-400">{icon}</span>
          {title}
        </h2>
        {subtitle && <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>}
      </div>
      {children}
    </Card>
  );
}

export function EnvBadge({ ok, label }: { ok: boolean; label: string }) {
  return (
    <Badge tone={ok ? "emerald" : "slate"}>
      {ok ? <CheckCircle2 className="h-3 w-3" /> : <XCircle className="h-3 w-3" />} {label}
    </Badge>
  );
}
