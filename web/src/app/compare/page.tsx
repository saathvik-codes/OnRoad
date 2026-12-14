"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import useSWR from "swr";
import { Plus, X } from "lucide-react";
import { fetcher, type Breakdown } from "@/lib/api";
import { inr, lakh } from "@/lib/format";
import { CarImage } from "@/components/car-image";
import { CarPicker } from "@/components/car-picker";
import { useCity, withCity } from "@/components/city";
import { Card, cn, Empty, SectionTitle, Skeleton } from "@/components/ui";

type Row = { id: string; name: string; model: string; brand: string; brand_slug: string; model_id: string; fuel: string | null; image_url: string | null;
  transmission: string | null; engine_cc: number | null; battery_kwh: number | null; seats: number | null; onroad: (Breakdown & { ex_showroom_inr: number }) | null };

const MAX = 4;

function CompareInner() {
  const sp = useSearchParams();
  const router = useRouter();
  const ids = (sp.get("ids") ?? "").split(",").filter(Boolean).slice(0, MAX);
  const { city } = useCity();
  const [adding, setAdding] = useState(false);
  const [onlyDiff, setOnlyDiff] = useState(false);
  const { data, error } = useSWR<Row[]>(ids.length ? withCity(`/compare?ids=${encodeURIComponent(ids.join(","))}`, city) : null, fetcher, { keepPreviousData: true });
  const setIds = (next: string[]) => router.replace(next.length ? `/compare?ids=${encodeURIComponent(next.join(","))}` : "/compare", { scroll: false });
  const rows = (data ?? []).filter((r) => ids.includes(r.id));
  const loading = ids.filter((id) => !rows.some((r) => r.id === id)).length;

  // refundable TCS comes back with the tax return, so it is left out of the comparison
  const cost = (r: Row) => (r.onroad ? r.onroad.total_inr - (r.onroad.refundable_inr ?? 0) : null);
  const costs = rows.map(cost).filter((n): n is number => n !== null).sort((a, b) => a - b);
  const cheapest = costs.length > 1 && costs[0] < costs[1] ? rows.find((r) => cost(r) === costs[0]) : undefined;

  const line = (r: Row, label: string) => r.onroad?.lines.find((l) => l.label.toLowerCase().startsWith(label))?.amount_inr ?? null;
  const all: [string, (r: Row) => string][] = [
    ["Ex-showroom", (r) => inr(r.onroad?.ex_showroom_inr)],
    ["Road tax", (r) => inr(line(r, "road tax"))],
    ["Third-party insurance", (r) => inr(line(r, "insurance: third"))],
    ["Own-damage insurance", (r) => inr(line(r, "insurance: own"))],
    ["TCS (refundable)", (r) => inr(r.onroad?.refundable_inr)],
    ["Fuel", (r) => r.fuel ?? "—"],
    ["Gearbox", (r) => r.transmission ?? "—"],
    ["Engine or battery", (r) => (r.engine_cc ? `${r.engine_cc} cc` : r.battery_kwh ? `${r.battery_kwh} kWh` : "—")],
    ["Seats", (r) => (r.seats ? String(r.seats) : "—")],
  ];
  const specs = all.map(([l, fn]) => [l, rows.map(fn)] as const).filter(([, v]) => v.some((x) => x !== "—") && (!onlyDiff || new Set(v).size > 1));
  const cols = { gridTemplateColumns: `repeat(${Math.max(rows.length + loading, 2)}, minmax(0, 1fr))` };
  const wide = rows.length + loading > 2 && "min-w-[560px] sm:min-w-0";        // three or four need a little sideways scroll on a phone

  return (
    <main className="mx-auto max-w-6xl px-5 pt-28 pb-24">
      <SectionTitle eyebrow="Compare" title="Side by side, on-road" sub={`The full price you pay in ${city}, not just ex-showroom.`} />
      {error && <Empty title="Couldn't load the comparison">Please try again in a moment.</Empty>}

      {ids.length > 0 && (
        <div className="-mx-5 overflow-x-auto px-5">
          <div className={cn(wide)}>
            <div className="grid gap-3" style={cols}>
              {rows.map((r) => (
                <div key={r.id} className="group relative min-w-0 rounded-2xl border border-line bg-panel p-3 sm:p-5">
                  <button onClick={() => setIds(ids.filter((i) => i !== r.id))} aria-label={`Remove ${r.model}`} className="absolute right-1 top-1 z-10 grid h-10 w-10 place-items-center text-mute hover:text-ink"><X className="h-4 w-4" /></button>
                  <Link href={`/cars/${r.model_id}`} className="block">
                    <div className="relative mt-5 aspect-[16/10]"><CarImage src={r.image_url} alt={`${r.brand} ${r.model}`} className="absolute inset-0 h-full w-full object-contain" /></div>
                    <p className="mt-3 truncate text-xs text-mute">{r.brand}</p>
                    <p className="truncate font-semibold text-ink group-hover:text-accent sm:text-lg">{r.model}</p>
                    <p className="line-clamp-2 min-h-8 text-xs text-mute sm:text-sm">{r.name}</p>
                  </Link>
                  <p className={cn("mt-3 text-xl font-bold tabular-nums sm:text-2xl", r === cheapest ? "text-good" : "text-ink")}>{lakh(cost(r))}</p>
                  <p className="text-xs text-mute">on-road</p>
                </div>
              ))}
              {Array.from({ length: error ? 0 : loading }, (_, i) => <Skeleton key={`s${i}`} className="h-72" />)}
              {ids.length === 1 && <button onClick={() => setAdding(true)} className="grid min-h-60 place-items-center rounded-2xl border-2 border-dashed border-line text-sm font-semibold text-ink hover:border-mute">
                <span className="text-center"><Plus className="mx-auto mb-2 h-6 w-6 text-accent" />Add the second</span></button>}
            </div>
            {rows.length > 1 && (
              <div className="mt-6">
                {specs.map(([label, values]) => (
                  <div key={label} className="border-b border-line py-3">
                    <p className="text-xs text-mute">{label}</p>
                    <div className="mt-1 grid gap-3" style={cols}>{values.map((v, i) => <p key={rows[i].id} className="min-w-0 break-words text-sm font-medium tabular-nums text-ink">{v}</p>)}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {rows.length > 1 && (
        <div className="mt-5 flex flex-wrap items-center justify-between gap-4">
          <label className="flex items-center gap-2 py-2 text-sm text-ink"><input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} className="h-4 w-4 accent-[#ff4d2e]" />Show only differences</label>
          {cheapest && <p className="text-sm font-semibold text-good">{cheapest.model} costs {inr(costs[1] - costs[0])} less on-road</p>}
        </div>
      )}

      {ids.length < MAX && (ids.length === 0 || adding
        ? <Card className="relative z-20 mt-6 max-w-xl p-5">
            <p className="mb-3 font-semibold text-ink">{ids.length ? "Add another" : "Pick the first car, bike or scooter"}</p>
            <CarPicker key={ids.length} onPick={(v) => { if (!ids.includes(v.id)) setIds([...ids, v.id]); setAdding(ids.length === 0); }} />
          </Card>
        : ids.length > 1 && <button onClick={() => setAdding(true)} className="mt-6 flex w-full items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-line py-4 text-sm font-semibold text-ink hover:border-mute">
            <Plus className="h-4 w-4 text-accent" />Add another</button>)}
    </main>
  );
}

export default function ComparePage() {
  return <Suspense><CompareInner /></Suspense>;
}
