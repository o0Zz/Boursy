import { useState, type DragEvent, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChartLine, Plus, X } from "lucide-react";
import { api, post } from "../api/client";
import type { ChartData, ChartRange, Dashboard as DashboardCfg, DashboardItem, Stock } from "../api/types";
import { Button, Card, cx, Empty, ErrorBox, Input, Loading, PageHeader, Select, Spinner, Tabs } from "../components/ui";
import MiniChart from "../components/MiniChart";
import { changeClass, fmtPct, fmtPrice } from "../lib/format";

const RANGES: { value: ChartRange; label: string }[] = [
  { value: "1d", label: "1D" },
  { value: "2d", label: "2D" },
  { value: "3d", label: "3D" },
  { value: "1w", label: "1W" },
  { value: "2w", label: "2W" },
  { value: "1m", label: "1M" },
  { value: "2m", label: "2M" },
  { value: "6m", label: "6M" },
  { value: "1y", label: "1Y" },
  { value: "2y", label: "2Y" },
];
const DAILY: ChartRange[] = ["6m", "1y", "2y"];

export default function Dashboard() {
  const qc = useQueryClient();
  const cfg = useQuery({ queryKey: ["dashboard"], queryFn: () => api<DashboardCfg>("/dashboard") });
  const stocks = useQuery({ queryKey: ["stocks"], queryFn: () => api<Stock[]>("/stocks") });
  const [query, setQuery] = useState("");
  const [dragging, setDragging] = useState(false);

  const save = useMutation({
    mutationFn: (next: DashboardCfg) => api<DashboardCfg>("/dashboard", { method: "PUT", body: JSON.stringify(next) }),
    onMutate: (next) => qc.setQueryData(["dashboard"], next),
    onError: () => qc.invalidateQueries({ queryKey: ["dashboard"] }),
  });
  // Read the cache, not the render closure: `add` calls this after its request returns.
  const update = (patch: Partial<DashboardCfg>) => {
    const current = qc.getQueryData<DashboardCfg>(["dashboard"]);
    if (current) save.mutate({ ...current, ...patch });
  };

  const add = useMutation({
    mutationFn: (q: string) => post<DashboardItem>("/dashboard/resolve", { query: q }),
    onSuccess: (item) => {
      setQuery("");
      const items = qc.getQueryData<DashboardCfg>(["dashboard"])?.items ?? [];
      if (!items.some((i) => i.symbol === item.symbol)) update({ items: [...items, item] });
    },
  });
  const addQuery = (q: string) => {
    if (q.trim() && !add.isPending) add.mutate(q.trim());
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const raw = e.dataTransfer.getData("text/uri-list") || e.dataTransfer.getData("text/plain");
    const url = raw.split(/\r?\n/).find((l) => l.trim() && !l.startsWith("#"));
    if (url) addQuery(url);
  };

  if (cfg.error) return <ErrorBox error={cfg.error} />;
  if (!cfg.data) return <Loading />;
  const { items, range } = cfg.data;
  const shown = new Set(items.map((i) => i.symbol));
  const watchlist = (stocks.data ?? []).filter((s) => !shown.has(s.symbol));
  const bySymbol = new Map((stocks.data ?? []).map((s) => [s.symbol, s]));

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
          <div className="text-sm font-medium text-sky-200">Drop a Boursorama link to add its chart</div>
        </div>
      )}
      <PageHeader title="Dashboard" subtitle="Price charts side by side. Any Yahoo symbol, US stocks included." />
      <Card className="mb-4">
        <div className="flex flex-wrap items-center gap-3">
          <Tabs value={range} onChange={(r) => update({ range: r })} options={RANGES} />
          <form
            className="flex min-w-[240px] flex-1 gap-2"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              addQuery(query);
            }}
          >
            <Input placeholder="Yahoo symbol (NVDA, ORCL, NANO.PA) or Boursorama link" value={query} onChange={(e) => setQuery(e.target.value)} />
            <Button type="submit" variant="primary" loading={add.isPending}>
              <Plus className="h-4 w-4" /> Add
            </Button>
          </form>
          {watchlist.length > 0 && (
            <Select
              value=""
              onChange={(e) => {
                const s = bySymbol.get(e.target.value);
                if (s) update({ items: [...items, { symbol: s.symbol, name: s.name }] });
              }}
              className="!w-auto"
            >
              <option value="">Add from watchlist…</option>
              {watchlist.map((s) => (
                <option key={s.symbol} value={s.symbol}>
                  {s.name} ({s.symbol})
                </option>
              ))}
            </Select>
          )}
        </div>
        {add.error && (
          <div className="mt-3">
            <ErrorBox error={add.error} />
          </div>
        )}
      </Card>
      {items.length === 0 ? (
        <Card>
          <Empty icon={<ChartLine className="h-6 w-6" />} title="No charts yet">
            Add a symbol, pick one from the watchlist, or drop a Boursorama link here.
          </Empty>
        </Card>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => (
            <ChartCard
              key={item.symbol}
              item={item}
              range={range}
              currency={bySymbol.get(item.symbol)?.currency}
              inWatchlist={bySymbol.has(item.symbol)}
              onRemove={() => update({ items: items.filter((i) => i.symbol !== item.symbol) })}
            />
          ))}
        </div>
      )}
    </div>
  );
}

function ChartCard({
  item,
  range,
  currency,
  inWatchlist,
  onRemove,
}: {
  item: DashboardItem;
  range: ChartRange;
  currency?: string;
  inWatchlist: boolean;
  onRemove: () => void;
}) {
  const intraday = !DAILY.includes(range);
  const q = useQuery({
    queryKey: ["chart", item.symbol, range],
    queryFn: () => api<ChartData>(`/dashboard/chart/${encodeURIComponent(item.symbol)}?range=${range}`),
    refetchInterval: intraday ? 120_000 : false,
    retry: 1,
  });
  const d = q.data;
  const title = <span className="truncate font-medium text-white">{item.name}</span>;
  return (
    <Card>
      <div className="mb-2 flex items-start justify-between gap-2">
        <div className="min-w-0">
          {inWatchlist ? (
            <Link to={`/stocks/${item.symbol}`} className="block truncate hover:underline">
              {title}
            </Link>
          ) : (
            <div className="truncate">{title}</div>
          )}
          <div className="text-xs text-slate-500">{item.symbol}</div>
        </div>
        <div className="flex items-start gap-2">
          {d && (
            <div className="text-right">
              <div className="num text-sm text-white">{fmtPrice(d.last, currency)}</div>
              <div className={cx("num text-xs", changeClass(d.change_pct))}>{fmtPct(d.change_pct)}</div>
            </div>
          )}
          <button onClick={onRemove} className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-slate-200" title="Remove">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>
      {q.error ? (
        <ErrorBox error={q.error} />
      ) : !d ? (
        <div className="grid h-[180px] place-items-center">
          <Spinner />
        </div>
      ) : (
        <MiniChart points={d.points} up={(d.change_pct ?? 0) >= 0} intraday={intraday} />
      )}
    </Card>
  );
}
