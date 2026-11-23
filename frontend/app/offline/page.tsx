/** Shown by the service worker when the network is down. Static on purpose: it holds no data, so it can be kept on the device. */
export default function Offline() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-3 p-6 text-center">
      <h1 className="text-xl font-semibold">You are offline</h1>
      <p className="max-w-sm text-sm text-ink-soft">The console needs a connection: prices, orders and positions are never stored on this device. Check your network and try again.</p>
      <a href="/overview" className="rounded-lg bg-brand px-4 py-2 text-sm font-medium text-white">Try again</a>
    </main>
  );
}
