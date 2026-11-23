import type { MetadataRoute } from "next";

/** What a phone needs to install the console as an app: it opens full screen on the overview, in the console's own dark colour. Served at /manifest.webmanifest (public: the browser fetches it without the sign-in cookie). */
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Vinayak Trading Research Console",
    short_name: "Trading",
    description: "Markets, sectors, paper and live trading in one place.",
    start_url: "/overview",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    theme_color: "#0f172a",
    background_color: "#0f172a",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
  };
}
