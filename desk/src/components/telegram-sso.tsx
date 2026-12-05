"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";

type TgWebApp = { initData?: string; ready?: () => void; expand?: () => void };

function telegram(): TgWebApp | null {
  const w = window as unknown as { Telegram?: { WebApp?: TgWebApp } };
  return w.Telegram?.WebApp ?? null;
}

// BLACKBOX: inside the Telegram Mini App the lead is already signed in through the bot —
// exchange the signed initData for a session and go straight to the terminal. Outside Telegram
// (or when the bot has no session for this lead) the regular login form stays visible.
export function TelegramSso({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<"checking" | "form">("checking");

  useEffect(() => {
    const tg = telegram();
    try {
      tg?.ready?.();
      tg?.expand?.();
    } catch {}
    if (!tg?.initData) {
      setState("form");
      return;
    }
    let cancelled = false;
    fetch("/api/auth/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ initData: tg.initData }),
    })
      .then((r) => r.json().catch(() => ({})))
      .then((d: { ok?: boolean }) => {
        if (cancelled) return;
        if (d?.ok) window.location.replace("/app/trade");
        else setState("form");
      })
      .catch(() => !cancelled && setState("form"));
    return () => {
      cancelled = true;
    };
  }, []);

  if (state === "checking") {
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <Loader2 className="size-6 animate-spin opacity-70" />
      </div>
    );
  }
  return <>{children}</>;
}
