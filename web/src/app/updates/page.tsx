"use client";

// Everything new in the Indian car and bike market on one page: a short digest first (one lead story, then price changes,
// launches and offers), with a full list of each behind its own pill. News comes from publishers' feeds (/api/news);
// the rest is what changed in makers' own price lists and model pages (/api/updates).

import Link from "next/link";
import { useMemo, useState, type ReactNode } from "react";
import useSWR from "swr";

import { fetcher } from "@/lib/api";
import { inr, lakh } from "@/lib/format";
import { CarImage } from "@/components/car-image";
import { cn, Empty, SectionTitle, Skeleton } from "@/components/ui";
import { ago, NewsShowcase, type News } from "@/components/news-showcase";

type Update = { kind: "price" | "new" | "offer"; date: string; model_id: string | null; title: string; detail: string;
  source_url?: string | null; image_url?: string | null; brand?: string; model?: string; variants_changed?: number;
  example_variant?: string; old_inr?: number; new_inr?: number };

const VIEWS = [["all", "For you"], ["news", "News"], ["price", "Price changes"], ["new", "Launches"], ["offer", "Offers"]] as const;
type View = (typeof VIEWS)[number][0];

const day = (d: string) => new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const once = (list: Update[]) => [...new Map([...list].reverse().map((u) => [u.model_id ?? u.title, u])).values()].reverse();      // newest per model
const car = "group flex min-w-0 gap-4 rounded-2xl border border-line bg-panel p-4 transition hover:border-mute";

function Photo({ u, className }: { u: Update; className: string }) {
  return <div className={cn("relative shrink-0 overflow-hidden", className)}><CarImage src={u.image_url} alt="" className="absolute inset-0 h-full w-full object-contain" /></div>;
}

function Story({ n }: { n: News }) {
  return (
    <article className="flex gap-4 border-b border-line py-4">
      {n.image_url && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={n.image_url} alt="" loading="lazy" onError={(e) => { e.currentTarget.style.display = "none"; }} className="h-20 w-28 shrink-0 rounded-xl bg-panel-soft object-cover" />)}
      <div className="min-w-0">
        <a href={n.url} target="_blank" rel="noopener noreferrer" className="line-clamp-2 font-semibold leading-snug text-ink hover:underline">{n.title}</a>
        <p className="mt-1 text-sm text-mute">{n.source} · {ago(n.published)}</p>
        {n.model_id && <Link href={`/cars/${n.model_id}`} className="mt-1 inline-block text-sm font-medium text-accent hover:underline">{n.model_name} price</Link>}
      </div>
    </article>
  );
}

function Price({ u }: { u: Update }) {
  const by = (u.new_inr ?? 0) - (u.old_inr ?? 0);
  return (
    <Link href={u.model_id ? `/cars/${u.model_id}` : "#"} className={cn(car, "items-center")}>
      <Photo u={u} className="h-16 w-24" />
      <div className="min-w-0">
        <p className="truncate font-semibold text-ink">{u.brand} {u.model}</p>
        <p className={cn("text-sm font-semibold", by < 0 ? "text-good" : "text-accent")}>{by < 0 ? "Down" : "Up"} {inr(Math.abs(by))}</p>
        <p className="truncate text-sm text-mute">now {lakh(u.new_inr)} · {day(u.date)}</p>
      </div>
    </Link>
  );
}

function Launch({ u }: { u: Update }) {
  return (
    <Link href={u.model_id ? `/cars/${u.model_id}` : "#"} className={cn(car, "flex-col gap-3")}>
      <Photo u={u} className="aspect-[16/10] w-full" />
      <div className="min-w-0"><p className="truncate font-semibold text-ink">{u.model}</p><p className="truncate text-sm text-mute">{u.brand} · {day(u.date)}</p></div>
    </Link>
  );
}

/** A car with five offers is one card, not five. */
function Offer({ list }: { list: Update[] }) {
  const u = list[0]; const [name, ...rest] = u.title.split(": ");
  const until = u.detail.match(/until (\d{4}-\d\d-\d\d)/)?.[1];
  return (
    <div className={cn(car, "items-center")}>
      <Photo u={u} className="h-16 w-24" />
      <div className="min-w-0">
        {u.model_id ? <Link href={`/cars/${u.model_id}`} className="block truncate font-semibold text-ink hover:underline">{name}</Link> : <p className="truncate font-semibold text-ink">{name}</p>}
        <p className="line-clamp-2 text-sm text-good">{rest.join(": ")}</p>
        <p className="text-sm text-mute">{[until && `Until ${day(until)}`, list.length > 1 && `${list.length - 1} more`].filter(Boolean).join(" · ")}
          {u.source_url && <> <a href={u.source_url} target="_blank" rel="noopener noreferrer" className="underline">source</a></>}</p>
      </div>
    </div>
  );
}

function Section({ title, onAll, children }: { title: string; onAll?: () => void; children: ReactNode }) {
  return (
    <section>
      <div className="mb-3 flex items-center justify-between gap-4"><h2 className="font-display text-xl font-bold text-ink">{title}</h2>
        {onAll && <button onClick={onAll} className="py-2 text-sm font-semibold text-accent hover:underline">See all</button>}</div>
      {children}
    </section>
  );
}

export default function UpdatesPage() {
  const [view, setView] = useState<View>("all");
  const { data: news, error: e1 } = useSWR<News[]>("/news?limit=60", fetcher);
  const { data: ups, error: e2 } = useSWR<Update[]>("/updates?limit=100", fetcher);
  const { prices, launches, offers } = useMemo(() => {
    const l = ups ?? []; const by = new Map<string, Update[]>();
    for (const u of l) if (u.kind === "offer") { const k = u.model_id ?? u.title; by.set(k, [...(by.get(k) ?? []), u]); }
    return { prices: once(l.filter((u) => u.kind === "price" && u.old_inr && u.new_inr)), launches: once(l.filter((u) => u.kind === "new")), offers: [...by.values()] };
  }, [ups]);
  const show = (v: View) => { setView(v); window.scrollTo({ top: 0 }); };
  const all = view === "all";
  const cut = <T,>(l: T[], n: number) => (all ? l.slice(0, n) : l);
  const empty = (l: unknown[], text: string) => !all && ups && l.length === 0 && <Empty title={text}>Makers&apos; own websites are checked every few hours.</Empty>;

  return (
    <main className="mx-auto max-w-6xl px-5 pb-20 pt-28">
      <SectionTitle eyebrow="Updates" title="What's new in the auto world" />
      <div className="-mx-5 mb-8 flex gap-2 overflow-x-auto px-5 pb-1">
        {VIEWS.map(([k, l]) => (
          <button key={k} onClick={() => setView(k)} aria-pressed={view === k}
            className={cn("shrink-0 rounded-full border px-4 py-2 text-sm font-medium", view === k ? "border-ink bg-ink text-bg" : "border-line bg-panel text-ink hover:border-mute")}>{l}</button>
        ))}
      </div>
      {((e1 && (all || view === "news")) || (e2 && view !== "news")) && <Empty title="Couldn't load everything">Please try again in a moment.</Empty>}
      <div className="space-y-12">
        {all && <NewsShowcase limit={4} />}
        {!(view === "news" ? news || e1 : ups || e2) && <div className="grid gap-4 sm:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28" />)}</div>}

        {(view === "price" || (all && prices.length > 0)) && (
          <Section title="Price changes" onAll={all ? () => show("price") : undefined}>{empty(prices, "No price changes in the last four months")}
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{cut(prices, 6).map((u) => <Price key={u.model_id ?? u.title} u={u} />)}</div></Section>)}
        {(view === "new" || (all && launches.length > 0)) && (
          <Section title="New launches" onAll={all ? () => show("new") : undefined}>{empty(launches, "No new models in the last four months")}
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">{cut(launches, 4).map((u) => <Launch key={u.model_id ?? u.title} u={u} />)}</div></Section>)}
        {(view === "offer" || (all && offers.length > 0)) && (
          <Section title="Offers right now" onAll={all ? () => show("offer") : undefined}>{empty(offers, "No offers from makers right now")}
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{cut(offers, 6).map((l) => <Offer key={l[0].model_id ?? l[0].title} list={l} />)}</div></Section>)}
        {(view === "news" || all) && news && news.length > 0 && (
          <Section title={all ? "More news" : "News"} onAll={all ? () => show("news") : undefined}>
            <div className="grid gap-x-8 md:grid-cols-2">{(all ? news.slice(4, 12) : news).map((n) => <Story key={n.id} n={n} />)}</div>
            <p className="mt-4 text-xs text-mute">Headlines and images belong to their publishers and link to the full story.</p>
          </Section>)}
      </div>
    </main>
  );
}
