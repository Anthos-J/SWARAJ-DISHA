import React, { useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { AlertTriangle, Cpu, IndianRupee, Layers, TrendingUp } from 'lucide-react';
import { api } from '../api/client';
import LoadError from './LoadError';
import legendText from './legendText';
import { useAtlas } from '../state/AtlasContext';
import { formatDate, formatInrCr, formatUsd } from '../utils/formatters';
import useMarketSummary from '../utils/useMarketSummary';

export default function DemandRadar() {
  const { theme } = useAtlas();
  const isDark = theme === 'dark';
  const gridColor = isDark ? '#2A2622' : '#E2E8F0';
  const axisColor = isDark ? '#A8A29E' : '#475569';
  const leftAxisColor = isDark ? '#F59E0B' : '#B45309';
  const rightAxisColor = isDark ? '#94A3B8' : '#475569';
  const gpuBarColor = isDark ? '#D6B472' : '#B48A3E';
  const provBarColor = isDark ? '#10B981' : '#059669';
  const pipeBarColor = isDark ? '#F59E0B' : '#D97706';
  const siteBarColor = isDark ? '#94A3B8' : '#475569';
  const market = useMarketSummary();
  const [radar, setRadar] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    setError(null);
    api
      .getDemandRadar()
      .then((res) => current && setRadar(res))
      .catch((err) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [attempt]);

  if (error) {
    return (
      <div className="flex h-full items-center justify-center bg-obsidian text-center">
        <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />
      </div>
    );
  }

  if (!radar) {
    return (
      <div className="flex h-full items-center justify-center bg-obsidian text-sm text-muted">
        Loading ESDS Executive Demand Radar...
      </div>
    );
  }

  const { kpis, demand_by_gpu, demand_by_region, capex_recommendations, recent_briefs } = radar;

  const declaredBw = kpis.india_blackwell_declared_operators ?? 6;
  const pricedBw = kpis.india_blackwell_priced_operators ?? kpis.india_blackwell_priced_providers ?? 3;
  const quoteBw = Math.max(0, declaredBw - pricedBw);

  return (
    <div className="h-full overflow-y-auto bg-obsidian p-4 lg:p-6 space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ivory">
            ESDS Executive Demand Radar
          </h1>
          <p className="mt-1 text-xs text-muted">
            Live enterprise demand intelligence cross-referenced against verified global AI Factory supply · FX:{' '}
            <span className="font-mono text-ivory">1 USD = ₹{kpis.usd_to_inr_rate}</span>
          </p>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          icon={TrendingUp}
          label="3-Year Pipeline (USD)"
          value={formatUsd(kpis.total_pipeline_usd, true)}
          sub={`Exact: ${formatUsd(kpis.total_pipeline_usd)}`}
          accent="champagne"
        />
        <StatCard
          icon={IndianRupee}
          label="3-Year Pipeline (INR)"
          value={formatInrCr(kpis.total_pipeline_inr_cr)}
          sub={`${kpis.total_briefs} active briefs (${kpis.split_triggered_briefs} split-arch)`}
          accent="emerald"
        />
        <StatCard
          icon={Cpu}
          label="Demanded Capacity"
          value={`${kpis.total_gpus_demanded.toLocaleString()} GPUs`}
          sub={`${kpis.total_mw_demanded.toFixed(3)} MW cluster envelope`}
        />
        <StatCard
          icon={Layers}
          label="India Blackwell Supply"
          value={`${declaredBw} Operators`}
          sub={`${pricedBw} Publicly Priced · ${quoteBw} Enterprise Quote (incl. ESDS)`}
          accent="amber"
        />
      </div>

      {/* Charts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-hairline bg-panel p-4">
          <h2 className="font-display text-sm font-semibold text-ivory">
            Pipeline &amp; GPU Demand by SKU
          </h2>
          <p className="mb-3 text-[11px] text-muted">
            Total GPUs requested vs. global clean-priced matchable providers
          </p>
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={demand_by_gpu} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                <CartesianGrid stroke={gridColor} strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="gpu_label" stroke={axisColor} fontSize={11} />
                <YAxis stroke={axisColor} fontSize={11} />
                <Tooltip content={<DarkTooltip />} />
                <Legend
                  formatter={legendText}
                  wrapperStyle={{ fontSize: '11px', color: axisColor, paddingTop: '6px' }}
                />
                <Bar
                  dataKey="total_gpus_requested"
                  name="GPUs Demanded"
                  fill={gpuBarColor}
                  radius={[4, 4, 0, 0]}
                />
                <Bar
                  dataKey="global_matchable_providers"
                  name="Global Clean-Priced Providers"
                  fill={provBarColor}
                  radius={[4, 4, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="rounded-xl border border-hairline bg-panel p-4">
          <h2 className="font-display text-sm font-semibold text-ivory">
            Regional Pipeline (USD M) vs. Matchable Supply Sites
          </h2>
          <p className="mb-3 text-[11px] text-muted">
            Dual-axis comparison separating 3-year deal pipeline ($M) from site count
          </p>
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={demand_by_region.map((r) => ({
                  ...r,
                  pipeline_m: Number((r.pipeline_usd / 1_000_000).toFixed(2)),
                }))}
                margin={{ top: 8, right: 12, left: 4, bottom: 8 }}
              >
                <CartesianGrid stroke={gridColor} strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="region" stroke={axisColor} fontSize={11} />
                <YAxis
                  yAxisId="left"
                  stroke={leftAxisColor}
                  fontSize={11}
                  tickFormatter={(v) => `$${v}M`}
                  label={{
                    value: 'Pipeline ($M)',
                    angle: -90,
                    position: 'insideLeft',
                    fill: leftAxisColor,
                    fontSize: 10,
                    offset: 4,
                  }}
                />
                <YAxis
                  yAxisId="right"
                  orientation="right"
                  stroke={rightAxisColor}
                  fontSize={11}
                  allowDecimals={false}
                  label={{
                    value: 'Matchable Sites',
                    angle: 90,
                    position: 'insideRight',
                    fill: rightAxisColor,
                    fontSize: 10,
                    offset: 6,
                  }}
                />
                <Tooltip content={<DarkTooltip unitMap={{ pipeline_m: '$M', matchable_supply_sites: ' sites' }} />} />
                <Legend
                  formatter={legendText}
                  wrapperStyle={{ fontSize: '11px', color: axisColor, paddingTop: '6px' }}
                />
                <Bar
                  yAxisId="left"
                  dataKey="pipeline_m"
                  name="Pipeline ($M)"
                  fill={pipeBarColor}
                  radius={[4, 4, 0, 0]}
                />
                <Bar
                  yAxisId="right"
                  dataKey="matchable_supply_sites"
                  name="Matchable Sites"
                  fill={siteBarColor}
                  radius={[4, 4, 0, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* CapEx Recommendations */}
      <div className="rounded-xl border border-hairline bg-panel p-4">
        <div className="mb-3 flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 text-champagne" />
          <h2 className="font-display text-sm font-semibold text-ivory">
            Strategic ESDS CapEx Expansion Recommendations
          </h2>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {capex_recommendations.map((rec) => (
            <div
              key={rec.title}
              className="rounded-xl border border-hairline bg-obsidian/80 p-3.5 flex flex-col justify-between"
            >
              <div>
                <span
                  className={`inline-block rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                    rec.priority === 'HIGH'
                      ? 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300'
                      : 'border-champagne/40 bg-champagne/10 text-champagne'
                  }`}
                >
                  {rec.priority} PRIORITY
                </span>
                <h3 className="mt-2 text-sm font-semibold text-ivory">{rec.title}</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-muted">{rec.rationale}</p>
              </div>
              <div className="mt-3 rounded-lg border border-emerald-300 bg-emerald-50 p-2 text-[11px] text-emerald-900 dark:border-emerald-500/25 dark:bg-emerald-500/10 dark:text-emerald-300">
                <strong className="font-semibold">Action:</strong> {rec.target_action}
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Briefs Table */}
      <div className="rounded-xl border border-hairline bg-panel overflow-hidden">
        <div className="border-b border-hairline bg-elevated px-4 py-2.5 text-xs font-semibold text-ivory">
          Tracked Client Briefs (Seeded + Live Submissions)
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-hairline text-[10px] uppercase tracking-wider text-muted">
              <tr>
                <th className="px-4 py-2">Client</th>
                <th className="px-4 py-2">Workload</th>
                <th className="px-4 py-2">Cluster</th>
                <th className="px-4 py-2">Power MW</th>
                <th className="px-4 py-2">Region</th>
                <th className="px-4 py-2">3-Yr Est. Value</th>
                <th className="px-4 py-2">Architecture</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline/60">
              {recent_briefs.map((b) => (
                <tr key={b.brief_id} className="hover:bg-elevated/40">
                  <td className="px-4 py-2.5 font-medium text-ivory">
                    {b.client_name}
                    {b.is_confidential && (
                      <span className="ml-2 rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 font-mono text-[9px] text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
                        BLIND
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2.5 font-mono text-muted">{b.workload_type}</td>
                  <td className="px-4 py-2.5 font-mono tabular-nums text-champagne">
                    {b.gpu_count}× {b.gpu_label}
                  </td>
                  <td className="px-4 py-2.5 font-mono tabular-nums text-ivory">
                    {b.cluster_power_mw.toFixed(3)} MW
                  </td>
                  <td className="px-4 py-2.5 text-ivory">{b.region}</td>
                  <td className="px-4 py-2.5 font-mono tabular-nums text-emerald-700 dark:text-emerald-300">
                    {formatUsd(b.estimated_3yr_value_usd)}
                  </td>
                  <td className="px-4 py-2.5">
                    {b.has_split_plan ? (
                      <span className="rounded border border-champagne/40 bg-champagne/10 px-2 py-0.5 text-[10px] text-champagne">
                        Hybrid Split
                      </span>
                    ) : (
                      <span className="rounded border border-hairline bg-obsidian px-2 py-0.5 text-[10px] text-muted">
                        Single Region
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {market?.news.length > 0 && (
        <section aria-labelledby="radar-news" className="rounded-xl border border-hairline bg-panel p-4">
          <h2 id="radar-news" className="font-display text-sm font-semibold text-ivory">AI infrastructure news</h2>
          <ul className="mt-2 divide-y divide-hairline text-xs">
            {market.news.map((n) => (
              <li key={n.url} className="py-2">
                <a href={n.url} target="_blank" rel="noreferrer" className="font-medium text-ivory hover:text-champagne hover:underline">
                  {n.title}
                </a>
                <span className="block text-muted">{formatDate(n.published)} · {n.source}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function DarkTooltip({ active, payload, label, unitMap = {} }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-champagne/40 bg-panel/95 px-3 py-2 text-xs shadow-panel backdrop-blur-md">
      <div className="mb-1 font-display font-semibold text-ivory">{label}</div>
      <div className="space-y-1">
        {payload.map((entry) => {
          const suffix = unitMap[entry.dataKey] || '';
          const valStr = suffix === '$M' ? `$${entry.value}M` : `${entry.value}${suffix}`;
          return (
            <div key={entry.dataKey} className="flex items-center justify-between gap-4">
              <span className="flex items-center gap-1.5 text-muted">
                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: entry.color }} />
                {entry.name}
              </span>
              <span className="font-mono font-semibold text-ivory tabular-nums">{valStr}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function StatCard({ icon: Icon, label, value, sub, accent = 'default' }) {
  const accentColor =
    accent === 'champagne'
      ? 'text-champagne'
      : accent === 'emerald'
      ? 'text-emerald-700 dark:text-emerald-400'
      : accent === 'amber'
      ? 'text-amber-700 dark:text-amber-300'
      : 'text-ivory';
  return (
    <div className="rounded-xl border border-hairline bg-panel p-4">
      <div className="flex items-center justify-between">
        <span className="text-[11px] uppercase tracking-wider text-muted">{label}</span>
        <Icon className={`h-4 w-4 ${accentColor}`} />
      </div>
      <div className={`mt-2 font-mono text-2xl font-bold tabular-nums ${accentColor}`}>
        {value}
      </div>
      <div className="mt-1 text-[11px] text-muted">{sub}</div>
    </div>
  );
}
