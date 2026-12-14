import { useMemo } from "react";
import useSWR from "swr";
import { fetcher } from "@/lib/api";

/** Narrows a filtered list to what the server's forgiving search finds (any case, order, small misspellings, "scooty"), best match first. */
export function useSearched<T extends { id: string }>(list: T[] | undefined, q: string): { items: T[]; ready: boolean } {
  const text = q.trim();
  const { data: hits, error } = useSWR<{ id: string }[]>(text.length >= 2 ? `/search?q=${encodeURIComponent(text)}` : null, fetcher);
  const items = useMemo(() => {
    if (text.length < 2) return list ?? [];
    const rank = new Map((hits ?? []).map((h, i) => [h.id, i]));
    return (list ?? []).filter((m) => rank.has(m.id)).sort((a, b) => rank.get(a.id)! - rank.get(b.id)!);
  }, [list, hits, text]);
  return { items, ready: Boolean(list) && (text.length < 2 || Boolean(hits) || Boolean(error)) };
}
