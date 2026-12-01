import { useMemo, useState, type ClipboardEvent, type DragEvent, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Link2, Plus, Search } from "lucide-react";
import { api, patch, post } from "../api/client";
import type { Bucket, Stock } from "../api/types";
import { Badge, BucketBadge, Button, Callout, Card, cx, ErrorBox, Field, Input, Loading, Modal, PageHeader, ScoreBadge, Select, Tabs, TrendBadge } from "../components/ui";
import { changeClass, fmtNum, fmtPct, fmtPrice, fmtShortDate } from "../lib/format";

type Filter = "all" | Bucket | "uptrend" | "inactive";
type Sort = "name" | "change" | "score" | "rsi";

export default function Watchlist() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("name");
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const [link, setLink] = useState("");
  const [dragging, setDragging] = useState(false);
  const stocks = useQuery({ queryKey: ["stocks"], queryFn: () => api<Stock[]>("/stocks") });

  const fromLink = useMutation({
    mutationFn: async (url: string) => {
      const stock = await post<Stock>("/stocks/from-link", { url });
      // A refresh already running answers 409; the nightly refresh then downloads the history.
      await post("/system/refresh", { symbols: [stock.symbol] }).catch(() => undefined);
      return stock;
    },
    onSuccess: () => {
      setLink("");
      qc.invalidateQueries({ queryKey: ["stocks"] });
    },
  });
  const addLink = (text: string) => {
    const url = text.trim();
    if (url && !fromLink.isPending) fromLink.mutate(url);
  };
  const onPaste = (e: ClipboardEvent<HTMLInputElement>) => {
    const text = e.clipboardData.getData("text");
    if (/boursorama|boursobank/i.test(text)) {
      e.preventDefault();
      setLink(text.trim());
      addLink(text);
    }
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    // text/uri-list may hold several links and "#" comment lines; take the first link.
    const raw = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");
    const url = raw.split(/\r?\n/).find((l) => l.trim() && !l.startsWith("#"));
    if (url) addLink(url);
  };

  const toggle = useMutation({
    mutationFn: (s: Stock) => patch<Stock>(`/stocks/${s.symbol}`, { active: !s.active }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["stocks"] }),
  });

  const rows = useMemo(() => {
    let all = stocks.data ?? [];
    if (filter === "inactive") all = all.filter((s) => !s.active);
    else {
      all = all.filter((s) => s.active);
      if (filter === "core" || filter === "growth") all = all.filter((s) => s.bucket === filter);
      if (filter === "uptrend") all = all.filter((s) => s.trend === "up");
    }
    const q = query.trim().toLowerCase();
    if (q) all = all.filter((s) => s.name.toLowerCase().includes(q) || s.symbol.toLowerCase().includes(q));
    const key: Record<Sort, (s: Stock) => number | string> = {
      name: (s) => s.name.toLowerCase(),
      change: (s) => -(s.snapshot?.change_1d_pct ?? -999),
      score: (s) => -(s.ai?.score ?? -1),
      rsi: (s) => s.snapshot?.rsi14 ?? 999,
    };
    return [...all].sort((a, b) => (key[sort](a) < key[sort](b) ? -1 : key[sort](a) > key[sort](b) ? 1 : 0));
  }, [stocks.data, filter, sort, query]);

  if (stocks.error) return <ErrorBox error={stocks.error} />;

  return (
    <div
      className="relative"
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={onDrop}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-20 flex items-start justify-center rounded-xl border-2 border-dashed border-sky-400/70 bg-slate-950/70 pt-32">
          <div className="flex items-center gap-2 text-sm font-medium text-sky-200">
            <Link2 className="h-5 w-5" /> Drop a Boursorama link to add the stock
          </div>
        </div>
      )}
      <PageHeader
        title="Watchlist"
        subtitle="European stocks are traded in the PEA, the others (US listings...) in the CTO. Click a row for the chart and the AI research."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                addLink(link);
              }}
              className="relative w-72 max-w-full"
            >
              <Link2 className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-500" />
              <Input
                placeholder="Paste or drop a Boursorama link"
                value={link}
                onChange={(e) => setLink(e.target.value)}
                onPaste={onPaste}
                disabled={fromLink.isPending}
                className="pl-8"
              />
            </form>
            <Button variant="primary" onClick={() => setAdding(true)}>
              <Plus className="h-4 w-4" /> Add stock
            </Button>
          </div>
        }
      />
      {(fromLink.isPending || fromLink.error || fromLink.data) && (
        <div className="mb-4">
          {fromLink.isPending ? (
            <Callout tone="sky" icon={<Link2 className="h-4 w-4" />}>Reading the Boursorama page…</Callout>
          ) : fromLink.error ? (
            <ErrorBox error={fromLink.error} />
          ) : (
            fromLink.data && (
              <Callout tone="emerald" icon={<CheckCircle2 className="h-4 w-4" />}>
                Added {fromLink.data.name} ({fromLink.data.symbol}){fromLink.data.pea_eligible ? "" : " – not PEA-eligible: traded in the CTO only"}.
                Downloading its history.
              </Callout>
            )
          )}
        </div>
      )}
      <Card padded={false}>
        <div className="flex flex-wrap items-center gap-3 p-4">
          <Tabs
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: "All" },
              { value: "uptrend", label: "Uptrend" },
              { value: "core", label: "Core" },
              { value: "growth", label: "Growth" },
              { value: "inactive", label: "Paused" },
            ]}
          />
          <div className="relative min-w-[160px] flex-1 sm:max-w-xs">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-500" />
            <Input placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} className="pl-8" />
          </div>
          <Select value={sort} onChange={(e) => setSort(e.target.value as Sort)} className="!w-auto">
            <option value="name">Sort: name</option>
            <option value="change">Sort: 1-day change</option>
            <option value="score">Sort: AI score</option>
            <option value="rsi">Sort: RSI (low first)</option>
          </Select>
        </div>
        {stocks.isPending ? (
          <Loading />
        ) : (
          <div className="overflow-x-auto pb-2">
            <table className="table-base min-w-[880px]">
              <thead>
                <tr>
                  <th>Stock</th>
                  <th className="!text-right">Last</th>
                  <th className="!text-right">1 day</th>
                  <th>Trend</th>
                  <th className="!text-right">RSI</th>
                  <th className="!text-right">ATR %</th>
                  <th>AI</th>
                  <th>Last signal</th>
                  <th>Next event</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((s) => {
                  const snap = s.snapshot;
                  return (
                    <tr key={s.symbol} onClick={() => navigate(`/stocks/${s.symbol}`)} className="cursor-pointer transition-colors hover:bg-slate-800/40">
                      <td>
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-white">{s.name}</span>
                          {s.held_in.map((m) => (
                            <Badge key={m} tone={m === "live" ? "emerald" : "amber"}>held{m === "paper" ? " (paper)" : ""}</Badge>
                          ))}
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                          {s.symbol} · {s.country} <BucketBadge bucket={s.bucket} />
                          {s.last_error && <span className="text-rose-400" title={s.last_error}>data error</span>}
                        </div>
                      </td>
                      <td className="num text-right">{fmtPrice(snap?.close, s.currency)}</td>
                      <td className={cx("num text-right", changeClass(snap?.change_1d_pct))}>{fmtPct(snap?.change_1d_pct)}</td>
                      <td><TrendBadge trend={s.trend} /></td>
                      <td className={cx("num text-right", rsiClass(snap?.rsi14))}>{fmtNum(snap?.rsi14, 0)}</td>
                      <td className="num text-right text-slate-400">{fmtNum(snap?.atr_pct, 1)}</td>
                      <td title={s.ai?.summary}><ScoreBadge score={s.ai?.score} /></td>
                      <td>
                        {s.last_signal ? (
                          <span className={cx("text-xs", s.last_signal.side === "buy" ? "text-emerald-300" : "text-rose-300")}>
                            {s.last_signal.side} · {fmtShortDate(s.last_signal.date)}
                          </span>
                        ) : (
                          <span className="text-slate-600">–</span>
                        )}
                      </td>
                      <td className="max-w-[180px] truncate text-xs text-slate-400" title={s.next_event?.title}>
                        {s.next_event ? `${fmtShortDate(s.next_event.date)} · ${s.next_event.title}` : "–"}
                      </td>
                      <td className="text-right">
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={(e) => {
                            e.stopPropagation();
                            toggle.mutate(s);
                          }}
                        >
                          {s.active ? "Pause" : "Track"}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <AddStockModal open={adding} onClose={() => setAdding(false)} />
    </div>
  );
}

function rsiClass(v: number | null | undefined) {
  if (v == null) return "";
  if (v >= 70) return "text-rose-300";
  if (v <= 30) return "text-emerald-300";
  return "";
}

function AddStockModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ symbol: "", name: "", country: "FR", bucket: "growth" });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const m = useMutation({
    mutationFn: async () => {
      await post("/stocks", { ...form, symbol: form.symbol.toUpperCase(), country: form.country.toUpperCase() });
      await post("/system/refresh", { symbols: [form.symbol.toUpperCase()] });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["stocks"] });
      onClose();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  return (
    <Modal open={open} onClose={onClose} title="Add a stock">
      <form onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <Field label="Yahoo symbol" hint="With the exchange suffix: .PA .AS .BR .DE .MI .MC .CO .ST .HE .LS, none for a US stock">
            <Input value={form.symbol} onChange={set("symbol")} placeholder="ALCLS.PA" required />
          </Field>
          <Field label="Name">
            <Input value={form.name} onChange={set("name")} required />
          </Field>
          <Field label="Country (ISO)" hint="EU/EEA headquarters: PEA. Others: CTO only">
            <Input value={form.country} onChange={set("country")} maxLength={2} required />
          </Field>
          <Field label="Bucket">
            <Select value={form.bucket} onChange={set("bucket")}>
              <option value="core">Core (large cap)</option>
              <option value="growth">Growth (small/mid, biotech)</option>
            </Select>
          </Field>
        </div>
        {m.error && <ErrorBox error={m.error} />}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={m.isPending}>Add and download history</Button>
        </div>
      </form>
    </Modal>
  );
}
