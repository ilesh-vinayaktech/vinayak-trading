import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Shell } from "@/components/layout/Shell";
import { RegisterServiceWorker } from "@/components/pwa/RegisterServiceWorker";
import { Providers } from "./providers";
import "./globals.css";

export const metadata: Metadata = {
  title: "Vinayak Trading Research Console",
  description: "Read-only view of data, benchmark and research state",
  applicationName: "Vinayak Trading",
  appleWebApp: { capable: true, title: "Trading", statusBarStyle: "black-translucent" },
  icons: { apple: "/icons/apple-touch-icon.png" },
};

// the colour of the phone's status bar, and use the whole screen (the layout keeps clear of the notch with env(safe-area-inset-*))
export const viewport: Viewport = { themeColor: "#0f172a", viewportFit: "cover" };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <RegisterServiceWorker />
        <Providers>
          <Shell>{children}</Shell>
        </Providers>
      </body>
    </html>
  );
}
