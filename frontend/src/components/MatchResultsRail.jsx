import React from 'react';
import {
  ArrowRight,
  GitBranch,
  Scale,
  ShieldAlert,
  Sparkles,
  X,
  Zap,
} from 'lucide-react';
import SampleTag from './SampleTag';
import { useAtlas } from '../state/AtlasContext';
import { clientRateFromWholesale } from '../utils/brokerage';
import { formatRate, formatUsd, getBucketMeta } from '../utils/formatters';

export default function MatchResultsRail() {
  const {
    activeMatch,
    matchRailOpen,
    setMatchRailOpen,
    clearMatchMode,
    focusFacility,
    loadTopMatchesIntoShortlist,
    deskMode,
    brokerageDesk,
    clientRateEnabled,
  } = useAtlas();

  if (!activeMatch || !matchRailOpen) return null;

  const { sizing, matches, split_plan, tco_summary, parser } = activeMatch;

  // Partner wholesale rates appear only in the internal Brokerage Desk view (decision D1)
  const displayRate = ({ pricing }) => {
    if (pricing.price_source !== 'partner_verified_live') return formatRate(pricing.usd_per_gpu_hour);
    if (deskMode === 'brokerage') return `${formatRate(pricing.usd_per_gpu_hour)} wholesale`;
    if (clientRateEnabled) return formatRate(clientRateFromWholesale(pricing.usd_per_gpu_hour, brokerageDesk));
    return 'Enterprise Quote';
  };

  return (
    <aside className="fixed bottom-8 left-0 top-14 z-30 flex w-full max-w-[400px] flex-col border-r border-hairline bg-panel/96 shadow-panel backdrop-blur-lg">
      {/* Header */}
      <div className="flex items-start justify-between gap-2 border-b border-hairline bg-elevated px-4 py-3">
        <div>
          <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-champagne">
            <Sparkles className="h-3 w-3" />
            Match Mode Active · {activeMatch.total_candidates_evaluated} Evaluated
          </div>
          <h2 className="mt-0.5 font-display text-sm font-semibold text-ivory truncate max-w-[300px]">
            {activeMatch.is_confidential ? `CONFIDENTIAL (${activeMatch.brief_id})` : activeMatch.client_name}
          </h2>
        </div>
        <button
          onClick={() => setMatchRailOpen(false)}
          title="Hide rail"
          aria-label="Hide match results"
          className="rounded-lg border border-hairline p-1 text-muted hover:text-ivory"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Compiled BoM */}
      <div className="border-b border-hairline bg-obsidian/90 px-4 py-3 space-y-2">
        <div className="flex items-center justify-between text-[10px] uppercase tracking-wider text-muted">
          <span>Compiled Hardware BoM</span>
          <span className="font-mono text-champagne">{sizing.node_count_8gpu} × 8-GPU Nodes</span>
        </div>
        <div className="grid grid-cols-3 gap-2">
          <MiniStat label="Target Cluster" value={`${sizing.gpu_count}× ${sizing.selected_gpu}`} accent="champagne" />
          <MiniStat label="Power Envelope" value={`${sizing.cluster_power_mw.toFixed(3)} MW`} accent="emerald" />
          <MiniStat label="3-Yr Est." value={formatUsd(tco_summary.estimated_3yr_deal_value_usd, true)} />
        </div>
        {sizing.physics_alias_note && (
          <div className="rounded border border-amber-300 bg-amber-50 px-2 py-1 text-[10px] text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200">
            {sizing.physics_alias_note}
          </div>
        )}
        {parser && (
          <div className="text-[10px] text-muted">
            Brief read by: <span className="text-ivory">{parser}</span>
          </div>
        )}
        <div className="flex gap-2">
          <button
            onClick={() => loadTopMatchesIntoShortlist(matches, 4)}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-ctaBg px-3 py-1.5 text-xs font-semibold text-ctaFg hover:opacity-90"
          >
            <Scale className="h-3.5 w-3.5" />
            <span>Load Top 4 into TCO Comparison</span>
          </button>
          <button
            onClick={clearMatchMode}
            className="rounded-lg border border-hairline bg-panel px-2.5 py-1.5 text-[11px] text-muted hover:text-ivory"
          >
            Clear
          </button>
        </div>
      </div>

      {/* Ranked Cards + Split Banner */}
      <div className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {split_plan && split_plan.triggered && (
          <div className="rounded-xl border border-champagne/50 bg-gradient-to-br from-champagne/15 to-emerald-500/10 p-3">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-champagne">
                <GitBranch className="h-3.5 w-3.5" />
                Hybrid 2-Region Split Plan
              </span>
              {split_plan.estimated_savings_pct != null && (
                <span className="rounded bg-emerald-100 px-1.5 py-0.5 font-mono text-[10px] font-bold text-emerald-800 dark:bg-emerald-500/25 dark:text-emerald-300">
                  ~{split_plan.estimated_savings_pct.toFixed(1)}% savings
                </span>
              )}
            </div>
            <div className="mt-2 flex items-center gap-2 text-[11px]">
              <button
                onClick={() =>
                  focusFacility(split_plan.training_leg.facility_id, [
                    split_plan.training_leg.lng,
                    split_plan.training_leg.lat,
                  ])
                }
                className="flex-1 rounded-lg border border-hairline bg-obsidian/80 p-2 text-left hover:border-champagne/60"
              >
                <div className="text-[9px] font-semibold uppercase text-amber-700 dark:text-amber-300">Training Leg</div>
                <div className="truncate font-semibold text-ivory">{split_plan.training_leg.provider_name}</div>
                <div className="font-mono text-[10px] text-champagne">
                  {formatRate(split_plan.training_leg.usd_per_gpu_hour)} · {split_plan.training_leg.country}
                </div>
              </button>
              <ArrowRight className="h-4 w-4 shrink-0 text-champagne" />
              <button
                onClick={() =>
                  focusFacility(split_plan.inference_leg.facility_id, [
                    split_plan.inference_leg.lng,
                    split_plan.inference_leg.lat,
                  ])
                }
                className="flex-1 rounded-lg border border-hairline bg-obsidian/80 p-2 text-left hover:border-emerald-500/60"
              >
                <div className="text-[9px] font-semibold uppercase text-emerald-700 dark:text-emerald-300">Inference Leg</div>
                <div className="truncate font-semibold text-ivory">{split_plan.inference_leg.provider_name}</div>
                <div className="font-mono text-[10px] text-emerald-700 dark:text-emerald-300">{split_plan.inference_leg.country}</div>
              </button>
            </div>
            <p className="mt-2 text-[10px] leading-snug text-ivory/85">{split_plan.rationale}</p>
            {split_plan.unmapped_cheaper_reference && (
              <p className="mt-1.5 text-[10px] text-amber-800 dark:text-amber-300/90">
                {split_plan.unmapped_cheaper_reference}
              </p>
            )}
          </div>
        )}

        {matches.map((m) => {
          const bm = getBucketMeta(m.supply_bucket);
          const isPrimaryEsds = m.recommendation_badge?.includes('PRIMARY RECOMMENDED');
          return (
            <div
              key={m.facility_id}
              onClick={() => focusFacility(m.facility_id, [m.lng, m.lat], 5.5)}
              className={`cursor-pointer rounded-xl border p-3 transition-all ${
                isPrimaryEsds
                  ? 'border-emerald-500/55 bg-emerald-500/10 shadow-emerald'
                  : m.rank <= 5
                  ? 'border-champagne/35 bg-obsidian/90 hover:border-champagne/70'
                  : 'border-hairline bg-obsidian/70 hover:border-hairline/80'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-1 mb-1">
                    <span className="rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] font-bold text-champagne">
                      #{m.rank}
                    </span>
                    <span className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold uppercase ${bm.bgClass}`}>
                      {bm.short}
                    </span>
                    {m.recommendation_badge && (
                      <span
                        className={`rounded px-1.5 py-0.5 font-mono text-[9px] font-semibold ${
                          isPrimaryEsds
                            ? 'bg-emerald-100 text-emerald-900 dark:bg-emerald-500/25 dark:text-emerald-200'
                            : 'bg-champagne/15 text-champagne'
                        }`}
                      >
                        {m.recommendation_badge}
                      </span>
                    )}
                  </div>
                  <div className="text-xs font-semibold text-ivory leading-snug">{m.site_name}</div>
                  <div className="text-[10px] text-muted">
                    {m.provider_name} · {m.country} ·{' '}
                    <span className="font-mono text-champagne">{displayRate(m)}</span>{' '}
                    {m.pricing.is_sample && <SampleTag />}
                  </div>
                </div>
                <div className="shrink-0 text-right">
                  <div className="font-mono text-lg font-bold tabular-nums text-champagne">
                    {m.fit_score.toFixed(1)}
                  </div>
                  <div className="text-[9px] uppercase text-muted">Fit</div>
                </div>
              </div>

              {/* 5-Dimension Sub-Score Bars */}
              <div className="mt-2.5 grid grid-cols-5 gap-1.5">
                <ScoreBar label="HW" value={m.sub_scores.hardware} color="#D6B472" />
                <ScoreBar label="RDY" value={m.sub_scores.readiness} color="#10B981" />
                <ScoreBar label="TCO" value={m.sub_scores.tco} color="#F59E0B" />
                <ScoreBar label="CMP" value={m.sub_scores.compliance} color="#94A3B8" />
                <ScoreBar label="TRS" value={m.sub_scores.trust} color="#EA580C" />
              </div>

              {/* Quick meta */}
              {m.risks.length > 0 && (
                <div className="mt-2 flex items-start gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-1 text-[10px] text-amber-900 dark:border-amber-500/25 dark:bg-amber-500/5 dark:text-amber-200/90">
                  <ShieldAlert className="mt-0.5 h-3 w-3 shrink-0 text-amber-700 dark:text-amber-400" />
                  <span className="line-clamp-2">{m.risks[0]}</span>
                </div>
              )}
              {m.energized_mw === 0 && (
                <div className="mt-1 flex items-center gap-1 text-[10px] text-amber-700 dark:text-amber-400">
                  <Zap className="h-3 w-3" /> 0 MW energized today
                </div>
              )}
            </div>
          );
        })}
      </div>
    </aside>
  );
}

function MiniStat({ label, value, accent = 'default' }) {
  return (
    <div className="rounded-lg border border-hairline bg-panel px-2 py-1.5">
      <div className="text-[9px] uppercase text-muted truncate">{label}</div>
      <div
        className={`font-mono text-[11px] font-semibold tabular-nums truncate ${
          accent === 'champagne' ? 'text-champagne' : accent === 'emerald' ? 'text-emerald-700 dark:text-emerald-400' : 'text-ivory'
        }`}
      >
        {value}
      </div>
    </div>
  );
}

function ScoreBar({ label, value, color }) {
  return (
    <div>
      <div className="flex justify-between font-mono text-[9px] text-muted">
        <span>{label}</span>
        <span className="text-ivory tabular-nums">{Math.round(value)}</span>
      </div>
      <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-elevated">
        <div className="h-full rounded-full" style={{ width: `${Math.min(100, value)}%`, backgroundColor: color }} />
      </div>
    </div>
  );
}
