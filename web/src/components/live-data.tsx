"use client";

import { SWRConfig } from "swr";

/** Every page re-checks the server every 15 minutes while it is on screen, and on returning to the tab (at most every five), so prices, offers and
 *  news change on screen without a reload. The server's own cache is cleared whenever new data arrives. */
export function LiveData({ children }: { children: React.ReactNode }) {
  return (
    <SWRConfig value={{ refreshInterval: 15 * 60_000, revalidateOnFocus: true, focusThrottleInterval: 5 * 60_000, revalidateOnReconnect: true, dedupingInterval: 60_000 }}>
      {children}
    </SWRConfig>
  );
}
