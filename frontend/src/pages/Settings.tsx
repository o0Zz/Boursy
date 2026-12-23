import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, CheckCircle2, Coins, KeyRound, RotateCcw, Save, ShieldAlert, SlidersHorizontal, Wallet } from "lucide-react";
import { api, post } from "../api/client";
import type { AppSettings, FeeModel, SettingsResponse } from "../api/types";
import { Badge, Button, Callout, cx, ErrorBox, Field, Input, Loading, Modal, PageHeader, Select, Toggle } from "../components/ui";
import { EnvBadge, Section } from "../components/settings";
import { useMode } from "../lib/mode";

type Kind = "pct" | "num" | "int" | "bool";
interface Spec {
  key: string;
  label: string;
  kind: Kind;
  hint?: string;
}

const STRATEGY: { title: string; fields: Spec[] }[] = [
  {
    title: "Buy signal",
    fields: [
      { key: "rsi_pullback", label: "Pullback: RSI went below", kind: "num" },
      { key: "pullback_lookback", label: "Pullback lookback (sessions)", kind: "int" },
      { key: "volume_mult", label: "Volume ≥ × 20-day average", kind: "num" },
      { key: "ai_min_score", label: "Minimum AI score", kind: "num" },
      { key: "event_block_days", label: "No buy before binary event (sessions)", kind: "int" },
      { key: "core_allow_earnings", label: "Core stocks may be bought before earnings", kind: "bool" },
      { key: "buy_limit_offset", label: "Buy limit above close", kind: "pct" },
    ],
  },
  {
    title: "Exits",
    fields: [
      { key: "stop_atr_mult", label: "Initial stop (× ATR)", kind: "num" },
      { key: "stop_cap_core", label: "Max stop distance, core", kind: "pct" },
      { key: "stop_cap_growth", label: "Max stop distance, growth", kind: "pct" },
      { key: "trail_trigger_r", label: "Start trailing after (× initial risk)", kind: "num" },
      { key: "trail_atr_mult", label: "Trailing stop (× ATR)", kind: "num" },
      { key: "trend_break_days", label: "Trend break: closes below SMA50", kind: "int" },
      { key: "exhaustion_rsi", label: "Exhaustion RSI (sell half)", kind: "num" },
      { key: "event_protect_days", label: "Reduce growth before event (sessions)", kind: "int" },
      { key: "time_stop_days", label: "Time stop (sessions)", kind: "int" },
      { key: "time_stop_min_gain", label: "Time stop: minimum gain", kind: "pct" },
      { key: "sell_limit_offset", label: "Sell limit below close", kind: "pct" },
    ],
  },
];

const RISK: Spec[] = [
  { key: "max_risk_per_trade", label: "Max risk per trade", kind: "pct", hint: "(entry − stop) × quantity, share of capital" },
  { key: "kill_switch_drawdown", label: "Kill switch drawdown", kind: "pct" },
  { key: "max_positions", label: "Max positions", kind: "int" },
  { key: "max_positions_small", label: "Max positions (small account)", kind: "int" },
  { key: "small_capital", label: "Small account below (€)", kind: "num" },
  { key: "max_weight_core", label: "Max weight, core", kind: "pct" },
  { key: "max_weight_growth", label: "Max weight, growth", kind: "pct" },
  { key: "max_weight_core_small", label: "Max weight, core (small)", kind: "pct" },
  { key: "max_weight_growth_small", label: "Max weight, growth (small)", kind: "pct" },
  { key: "min_cash_buffer", label: "Cash buffer", kind: "pct" },
  { key: "max_buys_per_day", label: "Max buy proposals per day", kind: "int" },
  { key: "max_fee_pct", label: "Max round-trip fees", kind: "pct" },
  { key: "reentry_cooldown_days", label: "Re-entry cooldown after stop (sessions)", kind: "int" },
];

export default function Settings() {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api<SettingsResponse>("/settings") });
  const [draft, setDraft] = useState<AppSettings | null>(null);
  useEffect(() => {
    if (q.data && !draft) setDraft(structuredClone(q.data.settings));
  }, [q.data, draft]);

  const save = useMutation({
    mutationFn: () => api<SettingsResponse>("/settings", { method: "PUT", body: JSON.stringify(draft) }),
    onSuccess: (data) => {
      qc.setQueryData(["settings"], data);
      setDraft(structuredClone(data.settings));
      for (const k of ["portfolios", "ai-status"]) qc.invalidateQueries({ queryKey: [k] });
    },
  });

  if (q.error) return <ErrorBox error={q.error} />;
  if (!draft || !q.data) return <Loading />;
  const dirty = JSON.stringify(draft) !== JSON.stringify(q.data.settings);
  const env = q.data.env;
  const setSection = <K extends keyof AppSettings>(k: K, v: AppSettings[K]) => setDraft({ ...draft, [k]: v });

  return (
    <div className="space-y-5">
      <PageHeader
        title="Settings"
        subtitle="Your portfolios, strategy, risk, fees and notifications. Other users have their own."
        action={
          <div className="flex gap-2">
            {dirty && <Button variant="ghost" onClick={() => setDraft(structuredClone(q.data.settings))}>Discard</Button>}
            <Button variant="primary" disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
              <Save className="h-4 w-4" /> Save
            </Button>
          </div>
        }
      />
      {save.error && <ErrorBox error={save.error} />}
      {save.isSuccess && !dirty && <Callout tone="emerald" icon={<CheckCircle2 className="h-4 w-4" />}>Saved.</Callout>}

      <Section icon={<Wallet className="h-4 w-4" />} title="Portfolios">
        <div className="grid gap-5 lg:grid-cols-3">
          <div className="space-y-3 rounded-xl bg-slate-950/40 p-4 ring-1 ring-inset ring-slate-800">
            <Toggle label="Paper portfolio (simulation)" hint="Proposals fill automatically on the next session." checked={draft.portfolios.paper_enabled} onChange={(v) => setSection("portfolios", { ...draft.portfolios, paper_enabled: v })} />
            <Field label="Starting capital (€)" hint="Applied right away while the portfolio has no trade, proposal or extra cash movement. After that, add a deposit in Positions or restart the portfolio below.">
              <Input type="number" value={draft.portfolios.paper_capital} onChange={(e) => setSection("portfolios", { ...draft.portfolios, paper_capital: Number(e.target.value) })} />
            </Field>
          </div>
          <div className="space-y-3 rounded-xl bg-slate-950/40 p-4 ring-1 ring-inset ring-slate-800">
            <Toggle label="Live PEA portfolio (semi-automatic)" hint="You place the orders at your broker and record the fills." checked={draft.portfolios.live_enabled} onChange={(v) => setSection("portfolios", { ...draft.portfolios, live_enabled: v })} />
            <Field label="Starting capital (€)" hint="Applied right away while the portfolio has no trade, proposal or extra cash movement. After that, add a deposit in Positions or restart the portfolio below.">
              <Input type="number" value={draft.portfolios.live_capital} onChange={(e) => setSection("portfolios", { ...draft.portfolios, live_capital: Number(e.target.value) })} />
            </Field>
          </div>
          <div className="space-y-3 rounded-xl bg-slate-950/40 p-4 ring-1 ring-inset ring-slate-800">
            <Toggle label="Live CTO portfolio (semi-automatic)" hint="Compte-titres: trades the stocks the PEA cannot hold (US listings...), after the US close." checked={draft.portfolios.cto_enabled} onChange={(v) => setSection("portfolios", { ...draft.portfolios, cto_enabled: v })} />
            <Field label="Starting capital (€)" hint="Applied right away while the portfolio has no trade, proposal or extra cash movement. After that, add a deposit in Positions or restart the portfolio below.">
              <Input type="number" value={draft.portfolios.cto_capital} onChange={(e) => setSection("portfolios", { ...draft.portfolios, cto_capital: Number(e.target.value) })} />
            </Field>
          </div>
        </div>
        <div className="mt-4">
          <Toggle
            label="Strategy twin of each live portfolio"
            hint="A simulated copy that starts with your cash and positions at the next close, then follows every proposal. Overview shows your result next to it. Restart a twin below to copy your portfolio again."
            checked={draft.portfolios.twin_enabled}
            onChange={(v) => setSection("portfolios", { ...draft.portfolios, twin_enabled: v })}
          />
        </div>
        <DangerZone />
      </Section>

      <Section icon={<SlidersHorizontal className="h-4 w-4" />} title="Strategy v1">
        {STRATEGY.map((group) => (
          <div key={group.title} className="mb-5 last:mb-0">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-500">{group.title}</h3>
            <Fields specs={group.fields} values={draft.strategy} defaults={q.data.defaults.strategy} onChange={(v) => setSection("strategy", v)} />
          </div>
        ))}
      </Section>

      <Section icon={<ShieldAlert className="h-4 w-4" />} title="Risk rules" subtitle="Enforced by code. The AI cannot override them.">
        <Fields specs={RISK} values={draft.risk} defaults={q.data.defaults.risk} onChange={(v) => setSection("risk", v as AppSettings["risk"])} />
      </Section>

      <Section icon={<Coins className="h-4 w-4" />} title="Fees: PEA" subtitle="Per order, capped at 0.5 % on a PEA. The paper portfolio uses them too.">
        <FeeEditor fees={draft.fees} presets={q.data.fee_presets} capped onChange={(v) => setSection("fees", v)} />
      </Section>

      <Section icon={<Coins className="h-4 w-4" />} title="Fees: CTO" subtitle="Per order, no legal cap. Check your broker's grid for US orders and currency exchange.">
        <FeeEditor fees={draft.cto_fees} presets={q.data.fee_presets} capped={false} onChange={(v) => setSection("cto_fees", v)} />
      </Section>

      <Section icon={<BellRing className="h-4 w-4" />} title="Notifications">
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-3">
            <Toggle label="Push (ntfy)" hint={`Server ${env.ntfy_url}`} checked={draft.notify.push} onChange={(v) => setSection("notify", { ...draft.notify, push: v })} />
            <Field label="Your ntfy topic" hint="Subscribe to it in the ntfy app. Anyone who knows it can read it: make it hard to guess.">
              <Input value={draft.notify.ntfy_topic} placeholder="boursy-…" onChange={(e) => setSection("notify", { ...draft.notify, ntfy_topic: e.target.value.trim() })} />
            </Field>
            <Toggle label="Email" hint={env.smtp ? "SMTP server configured" : "An admin must set the SMTP server in Admin"} checked={draft.notify.email} onChange={(v) => setSection("notify", { ...draft.notify, email: v })} />
            <Field label="Your email address">
              <Input type="email" value={draft.notify.mail_to} onChange={(e) => setSection("notify", { ...draft.notify, mail_to: e.target.value.trim() })} />
            </Field>
            <Toggle label="Notify paper proposals too" checked={draft.notify.paper_proposals} onChange={(v) => setSection("notify", { ...draft.notify, paper_proposals: v })} />
            <Field label="Sell reminder (days)" hint="A sell you do not act on is proposed again after each expiry. It is notified again only after this many days (0: each time).">
              <Input type="number" min={0} max={90} value={draft.notify.sell_reminder_days} onChange={(e) => setSection("notify", { ...draft.notify, sell_reminder_days: Number(e.target.value) })} />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Large move alert, core">
              <PctInput value={draft.notify.large_move_core} onChange={(v) => setSection("notify", { ...draft.notify, large_move_core: v })} />
            </Field>
            <Field label="Large move alert, growth">
              <PctInput value={draft.notify.large_move_growth} onChange={(v) => setSection("notify", { ...draft.notify, large_move_growth: v })} />
            </Field>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <EnvBadge ok={!!draft.notify.ntfy_topic} label="ntfy topic" />
          <EnvBadge ok={env.smtp && !!draft.notify.mail_to} label="email" />
          <EnvBadge ok={!!env.public_url} label="public URL" />
          <TestNotification />
        </div>
      </Section>
      <AccountSection />
    </div>
  );
}

function PctInput({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  return (
    <div className="relative">
      <Input type="number" step="any" value={Number((value * 100).toFixed(4))} onChange={(e) => onChange(Number(e.target.value) / 100)} className="pr-8" />
      <span className="pointer-events-none absolute right-3 top-2 text-sm text-slate-500">%</span>
    </div>
  );
}

function Fields({
  specs,
  values,
  defaults,
  onChange,
}: {
  specs: Spec[];
  values: Record<string, number | boolean>;
  defaults: Record<string, number | boolean>;
  onChange: (v: Record<string, number | boolean>) => void;
}) {
  const set = (k: string, v: number | boolean) => onChange({ ...values, [k]: v });
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {specs.map((s) => {
        const changed = values[s.key] !== defaults[s.key];
        const hint = s.hint ?? (changed ? `Default ${s.kind === "pct" ? `${Number(defaults[s.key]) * 100} %` : String(defaults[s.key])}` : undefined);
        if (s.kind === "bool")
          return (
            <div key={s.key} className="flex items-end pb-2">
              <Toggle label={s.label} checked={Boolean(values[s.key])} onChange={(v) => set(s.key, v)} />
            </div>
          );
        return (
          <Field key={s.key} label={<span className={cx(changed && "text-amber-300")}>{s.label}</span>} hint={hint}>
            {s.kind === "pct" ? (
              <PctInput value={Number(values[s.key])} onChange={(v) => set(s.key, v)} />
            ) : (
              <Input type="number" step={s.kind === "int" ? 1 : "any"} value={String(values[s.key])} onChange={(e) => set(s.key, Number(e.target.value))} />
            )}
          </Field>
        );
      })}
    </div>
  );
}

function FeeEditor({
  fees,
  presets,
  capped,
  onChange,
}: {
  fees: FeeModel;
  presets: Record<string, FeeModel>;
  capped: boolean;
  onChange: (f: FeeModel) => void;
}) {
  const pick = (key: string) => {
    const preset = structuredClone(presets[key] ?? fees);
    onChange(capped ? preset : { ...preset, cap_pct: null });
  };
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Broker preset">
          <Select value={fees.preset} onChange={(e) => pick(e.target.value)}>
            {Object.keys(presets).map((k) => (
              <option key={k} value={k}>{k.replace(/_/g, " ")}</option>
            ))}
          </Select>
        </Field>
        <Field label="Above the last tier">
          <PctInput value={fees.pct_above} onChange={(v) => onChange({ ...fees, pct_above: v })} />
        </Field>
        {capped && (
          <Field label="Cap per order">
            <PctInput value={fees.cap_pct ?? 0} onChange={(v) => onChange({ ...fees, cap_pct: v })} />
          </Field>
        )}
      </div>
      <div className="mt-3 flex flex-wrap gap-2 text-xs text-slate-400">
        {fees.tiers.map((t, i) => (
          <Badge key={i}>≤ {t.up_to >= 1e9 ? "any" : `${t.up_to} €`}: {t.fee} €</Badge>
        ))}
      </div>
      <FeeExamples fees={fees} />
    </>
  );
}

function FeeExamples({ fees }: { fees: FeeModel }) {
  const fee = (v: number) => {
    let f: number | null = null;
    for (const t of [...fees.tiers].sort((a, b) => a.up_to - b.up_to)) if (v <= t.up_to) { f = t.fee; break; }
    if (f == null) f = v * fees.pct_above;
    f = Math.max(f, fees.min_fee);
    if (fees.cap_pct != null) f = Math.min(f, v * fees.cap_pct);
    return f;
  };
  return (
    <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-5">
      {[200, 500, 1000, 2000, 5000].map((v) => (
        <div key={v} className="rounded-lg bg-slate-950/50 px-3 py-2 text-center ring-1 ring-inset ring-slate-800">
          <div className="text-[11px] text-slate-500">{v} € order</div>
          <div className="num text-sm font-medium text-white">{fee(v).toFixed(2)} €</div>
          <div className="num text-[11px] text-slate-500">{((fee(v) / v) * 100).toFixed(2)} %</div>
        </div>
      ))}
    </div>
  );
}

function AccountSection() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const m = useMutation({
    mutationFn: () => post("/auth/password", { current, new: next }),
    onSuccess: () => {
      setCurrent("");
      setNext("");
    },
  });
  return (
    <Section icon={<KeyRound className="h-4 w-4" />} title="Account">
      <form
        className="grid gap-4 sm:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          m.mutate();
        }}
      >
        <Field label="Current password">
          <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label="New password" hint="8 characters or more">
          <Input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        </Field>
        <div className="flex items-end gap-3 pb-0.5">
          <Button type="submit" disabled={!current || next.length < 8} loading={m.isPending}>
            Change password
          </Button>
          {m.isSuccess && <span className="text-xs text-emerald-300">Changed.</span>}
        </div>
      </form>
      {m.error && <div className="mt-3"><ErrorBox error={m.error} /></div>}
    </Section>
  );
}

function TestNotification() {
  const m = useMutation({ mutationFn: () => post<{ push: string; email: string; error: string | null }>("/settings/test-notification") });
  return (
    <span className="flex items-center gap-2">
      <Button size="sm" onClick={() => m.mutate()} loading={m.isPending}>
        <BellRing className="h-3.5 w-3.5" /> Send test
      </Button>
      {m.data && (
        <span className="text-xs text-slate-400">
          push {m.data.push} · email {m.data.email}
          {m.data.error && <span className="text-rose-300"> · {m.data.error}</span>}
        </span>
      )}
    </span>
  );
}

function DangerZone() {
  const qc = useQueryClient();
  const { portfolios } = useMode();
  const [reset, setReset] = useState<string | null>(null);
  const [confirm, setConfirm] = useState("");
  const kill = useMutation({
    mutationFn: (mode: string) => post(`/portfolios/${mode}/kill-switch/reset`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["portfolios"] }),
  });
  const doReset = useMutation({
    mutationFn: () => post(`/portfolios/${reset}/reset`, { confirm }),
    onSuccess: () => {
      for (const k of ["portfolios", "proposals", "trades", "equity"]) qc.invalidateQueries({ queryKey: [k] });
      setReset(null);
      setConfirm("");
    },
  });
  return (
    <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-800 pt-4">
      {portfolios.map((p) => (
        <span key={p.mode} className="flex gap-2">
          {p.kill_switch && (
            <Button variant="danger" size="sm" onClick={() => kill.mutate(p.mode)} loading={kill.isPending}>
              <ShieldAlert className="h-3.5 w-3.5" /> Reset kill switch ({p.mode})
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setReset(p.mode)}>
            <RotateCcw className="h-3.5 w-3.5" /> Restart {p.mode} portfolio
          </Button>
        </span>
      ))}
      <Modal open={reset != null} onClose={() => setReset(null)} title={`Restart the ${reset} portfolio?`}>
        <div className="space-y-4">
          <Callout tone="rose">This deletes every position, trade, proposal and equity point of the {reset} portfolio and starts again {reset?.endsWith("_sim") ? "as a copy of your live portfolio as it is today" : "with its starting capital"}. It cannot be undone.</Callout>
          <Field label={`Type "${reset}" to confirm`}>
            <Input value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          </Field>
          {doReset.error && <ErrorBox error={doReset.error} />}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setReset(null)}>Cancel</Button>
            <Button variant="danger" disabled={confirm !== reset} loading={doReset.isPending} onClick={() => doReset.mutate()}>Restart</Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
