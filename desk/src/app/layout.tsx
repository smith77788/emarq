import type { Metadata, Viewport } from "next";
import Script from "next/script";
// Self-hosted (no build-time fetch from Google; includes Cyrillic for Russian UI).
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-sans/700.css";
import { Providers } from "@/components/providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "Binodex · Partner Terminal",
  description: "Binodex partner desk",
  appleWebApp: {
    capable: true,
    title: "Binodex",
    statusBarStyle: "black-translucent",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#0b0e11",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <body
        className="antialiased"
        style={{ "--font-plex": "'IBM Plex Sans'" } as React.CSSProperties}
        suppressHydrationWarning
      >
        {/* BLACKBOX: Telegram Mini App bridge (initData for single sign-on from the bot). */}
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
