"use client";

// Monthly payment on any on-road price, or the other way round: the price a monthly budget can reach.
// Car-loan rates are the banks' own published starting rates (/api/loan-rates); dragging the rate uses your own.

import { useState, type ReactNode } from "react";
import useSWR from "swr";
import { emi } from "@/components/bank-loans";
import { Card, cn, Input, Label } from "@/components/ui";
import { fetcher } from "@/lib/api";
import { inr, lakh } from "@/lib/format";

type Rate = { bank: string; product: string; ev_only: number; min_pct: number | null; source_url: string };

function Slide({ label, value, min, max, step, at, onChange }: { label: ReactNode; value: string; min: number; max: number; step: number; at: number; onChange: (n: number) => void }) {
  return (
    <label className="block">
      <span className="flex items-baseline justify-between gap-3"><span className="text-sm text-mute">{label}</span><span className="font-semibold text-ink">{value}</span></span>
      <input type="range" min={min} max={max} step={step} value={Math.min(max, Math.max(min, at))} onChange={(e) => onChange(Number(e.target.value))} className="mt-2 h-6 w-full accent-[#ff4d2e]" />
    </label>
  );
}

export function EmiCalculator() {
  const [goal, setGoal] = useState<"emi" | "budget">("emi");
  const [price, setPrice] = useState(1_000_000);
  const [monthlyMax, setMonthlyMax] = useState(15_000);
  const [upfront, setUpfront] = useState(200_000);
  const [downPct, setDownPct] = useState(20);
  const [years, setYears] = useState(5);
  const [own, setOwn] = useState<number | null>(null);
  const [bank, setBank] = useState<string | null>(null);
  const { data } = useSWR<Rate[]>("/loan-rates", fetcher);
  const banks = (data ?? []).filter((r) => r.min_pct && !r.ev_only).sort((a, b) => a.min_pct! - b.min_pct!);
  const chosen = banks.find((b) => b.product === bank) ?? banks[0];
  const rate = own ?? chosen?.min_pct ?? 9;
  const months = years * 12;

  const perRupee = emi(1, rate, months);
  const reach = upfront + monthlyMax / perRupee;
  const down = goal === "emi" ? Math.round((price * downPct) / 100) : upfront;
  const loan = goal === "emi" ? price - down : reach - upfront;
  const monthly = Math.round(emi(loan, rate, months));
  const interest = Math.max(0, monthly * months - loan);
  const share = loan > 0 ? (interest / (loan + interest)) * 100 : 0;
  const faster = years > 1 ? Math.round(emi(loan, rate, months - 12)) : 0;
  const saves = years > 1 ? interest - (faster * (months - 12) - loan) : 0;

  return (
    <div className="grid gap-6 lg:grid-cols-[420px_1fr]">
      <Card className="h-fit space-y-5 p-6">
        <div className="flex rounded-full border border-line p-1 text-sm">
          {([["emi", "I know the price"], ["budget", "I know my budget"]] as const).map(([k, l]) => (
            <button key={k} onClick={() => setGoal(k)} aria-pressed={goal === k} className={cn("flex-1 rounded-full py-2", goal === k ? "bg-ink text-bg" : "text-mute")}>{l}</button>
          ))}
        </div>
        {goal === "emi" ? (
          <>
            <div><Label hint={price ? lakh(price) : undefined}>On-road price (₹)</Label>
              <Input inputMode="numeric" value={price ? price.toLocaleString("en-IN") : ""} onChange={(e) => setPrice(Number(e.target.value.replace(/\D/g, "").slice(0, 9)))} /></div>
            <Slide label={`Down payment · ${downPct}%`} value={inr(down)} min={0} max={80} step={5} at={downPct} onChange={setDownPct} />
          </>
        ) : (
          <>
            <Slide label="Each month" value={inr(monthlyMax)} min={2000} max={100000} step={500} at={monthlyMax} onChange={setMonthlyMax} />
            <Slide label="Upfront" value={inr(upfront)} min={0} max={2000000} step={10000} at={upfront} onChange={setUpfront} />
          </>
        )}
        <Slide label="Pay over" value={years === 1 ? "1 year" : `${years} years`} min={1} max={7} step={1} at={years} onChange={setYears} />
        <Slide label={own === null && chosen ? `Interest · ${chosen.bank}` : "Interest · your rate"} value={`${rate}%`} min={6} max={18} step={0.05} at={rate} onChange={(n) => setOwn(Math.round(n * 100) / 100)} />
      </Card>

      <div className="space-y-5">
        <Card className="p-6">
          <p className="text-sm text-mute">{goal === "emi" ? "You pay every month" : "You can look up to"}</p>
          <p className="text-4xl font-bold tabular-nums text-ink sm:text-5xl">{goal === "emi" ? inr(monthly) : lakh(reach)}</p>
          {goal === "budget" && <p className="mt-1 text-sm text-mute">on-road, taxes and insurance included</p>}
          <div className="mt-6 flex h-3 overflow-hidden rounded-full bg-accent-2" role="img" aria-label={`${Math.round(share)}% of what you repay is interest`}>
            <span className="ml-auto h-full bg-accent transition-[width] duration-300" style={{ width: `${share}%` }} />
          </div>
          <dl className="mt-5 grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
            {([["Loan", loan, "bg-accent-2"], ["Interest", interest, "bg-accent"], ["Upfront", down, null], ["Total", down + loan + interest, null]] as const).map(([l, v, dot]) => (
              <div key={l}><dt className="flex items-center gap-1.5 text-mute">{dot && <span className={cn("h-2 w-2 rounded-full", dot)} />}{l}</dt><dd className="mt-0.5 font-semibold tabular-nums text-ink">{inr(v)}</dd></div>
            ))}
          </dl>
        </Card>
        {goal === "emi" && saves > 0 && (
          <button onClick={() => setYears(years - 1)} className="flex w-full items-center justify-between gap-4 rounded-2xl border border-line bg-panel-soft p-5 text-left hover:border-mute">
            <span><span className="block font-semibold text-ink">Finish a year sooner, save {inr(saves)}</span><span className="text-sm text-mute">{inr(faster - monthly)} more each month</span></span>
            <span className="shrink-0 text-sm font-semibold text-good">Try it</span>
          </button>
        )}
        {banks.length > 0 && (
          <Card className="p-6">
            <p className="font-semibold text-ink">Car-loan rates published by banks</p>
            <div className="mt-3 divide-y divide-line">
              {banks.map((b) => (
                <div key={b.product} className="flex items-center gap-3 py-2.5 text-sm">
                  <button onClick={() => { setBank(b.product); setOwn(null); }} aria-pressed={own === null && chosen === b} className="flex min-w-0 flex-1 items-center justify-between gap-3 py-1 text-left">
                    <span className="min-w-0"><span className={cn("block truncate font-medium", own === null && chosen === b ? "text-accent" : "text-ink")}>{b.bank}</span>
                      <span className="text-mute">{inr(emi(loan, b.min_pct!, months))} a month</span></span>
                    <span className="shrink-0 font-semibold text-ink">from {b.min_pct}%</span>
                  </button>
                  <a href={b.source_url} target="_blank" rel="noreferrer" className="shrink-0 text-mute underline">source</a>
                </div>
              ))}
            </div>
            <p className="mt-3 text-xs text-mute">Starting rates. The bank sets yours from your credit score.</p>
          </Card>
        )}
      </div>
    </div>
  );
}
