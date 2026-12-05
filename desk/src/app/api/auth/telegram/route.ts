import { cookies } from "next/headers";

// BLACKBOX: single sign-on from the Telegram bot.
// The Mini App sends its signed Telegram initData here; the bot (which already holds the lead's
// Binodex session) verifies the signature and hands back a live ACCESS token only. The refresh
// token never leaves the bot: Binodex refresh tokens are single-use and a second holder rotating
// the same family would log the lead out everywhere. When the access cookie lapses, the client
// simply repeats this exchange.
export async function POST(request: Request) {
  const botUrl = (process.env.BOT_API_URL || "").replace(/\/$/, "");
  const secret = process.env.DESK_SHARED_SECRET || "";
  if (!botUrl || !secret) {
    return Response.json({ error: { message: "Telegram sign-in is not configured" } }, { status: 501 });
  }
  let initData = "";
  try {
    initData = String((await request.json())?.initData ?? "");
  } catch {
    initData = "";
  }
  if (!initData || initData.length > 4096) {
    return Response.json({ error: { message: "Bad request" } }, { status: 400 });
  }
  let res: Response;
  try {
    res = await fetch(`${botUrl}/api/desk/token`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Desk-Secret": secret },
      body: JSON.stringify({ tgdata: initData }),
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
  } catch {
    return Response.json({ error: { message: "Bot is unreachable" } }, { status: 502 });
  }
  const data = (await res.json().catch(() => ({}))) as {
    access_token?: string;
    expires_at?: number | null;
    need?: string;
  };
  if (!res.ok) {
    return Response.json({ error: { message: "Telegram sign-in rejected" } }, { status: res.status });
  }
  if (!data.access_token) {
    return Response.json({ ok: false, need: data.need || "login" });
  }
  const now = Math.floor(Date.now() / 1000);
  const left = data.expires_at ? data.expires_at - now : 3600;
  const maxAge = Math.max(60, Math.min(3600, left));
  (await cookies()).set("broker_access", data.access_token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge,
  });
  return Response.json({ ok: true });
}
