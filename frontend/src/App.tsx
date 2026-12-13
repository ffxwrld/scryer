import { SystemStatusBar } from './components/SystemStatusBar';

const PILLARS = [
  {
    id: 'market',
    title: 'Live Market & Anomaly Monitor',
    phase: 'v1–v2',
    description: '24/7 equities, ETFs, crypto (Binance WS), FX feeds, and Z-score anomaly alerts.',
  },
  {
    id: 'portfolio',
    title: 'Multi-Currency Portfolio & Stress Lab',
    phase: 'v1–v2',
    description: 'Decimal accounting, FX attribution, drawdown, VaR, and tax-aware rebalancing.',
  },
  {
    id: 'insiders',
    title: 'SEC Form 4 Insider Cluster Radar',
    phase: 'v2',
    description: 'Automated SEC EDGAR Form 4 ingestion, cluster-buy detection, and chart markers.',
  },
  {
    id: 'research',
    title: 'Evidence-Backed Bull vs. Bear Brief',
    phase: 'v3',
    description: 'Grounded SEC 10-K/10-Q synthesis with hard citations, Redis cache, and cost caps.',
  },
] as const;

export function App() {
  return (
    <div className="min-h-screen bg-zinc-950 text-zinc-100">
      <SystemStatusBar />

      <main className="mx-auto max-w-6xl px-6 py-12">
        <section className="mb-10">
          <p className="font-mono text-xs tracking-widest text-emerald-400 uppercase">
            24/7 Live Market &amp; Portfolio Intelligence
          </p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-zinc-50">
            Scryer Foundation Shell
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-zinc-400">
            Monorepo walking skeleton connected to FastAPI, TimescaleDB, and Redis. Business modules
            will be mounted here starting in Phase 1.
          </p>
        </section>

        <section className="grid gap-4 sm:grid-cols-2">
          {PILLARS.map((pillar) => (
            <article
              key={pillar.id}
              className="rounded-lg border border-zinc-800/80 bg-zinc-900/50 p-5"
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-medium text-zinc-100">{pillar.title}</h2>
                <span className="rounded border border-zinc-800 bg-zinc-950 px-2 py-0.5 font-mono text-[11px] text-zinc-400">
                  {pillar.phase}
                </span>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-zinc-400">{pillar.description}</p>
            </article>
          ))}
        </section>
      </main>
    </div>
  );
}
