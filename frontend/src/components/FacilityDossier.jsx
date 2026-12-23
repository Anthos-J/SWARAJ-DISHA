import React, { useEffect, useState } from 'react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  AlertTriangle,
  BadgeCheck,
  Check,
  ChevronDown,
  ChevronUp,
  Cpu,
  ExternalLink,
  MapPin,
  Plus,
  ShieldCheck,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import {
  COMMITMENT_LABELS,
  PRECISION_LABELS,
  formatInterconnect,
  formatMw,
  formatRate,
  getBucketMeta,
} from '../utils/formatters';
import { latencyNote } from '../utils/geo';

export default function FacilityDossier() {
  const {
    selectedFacilityId,
    setSelectedFacilityId,
    shortlistIds,
    toggleShortlist,
    focusFacility,
    deskMode,
    theme,
    latencyHub,
  } = useAtlas();
  const { isOps } = useAuth();
  const isDark = theme === 'dark';
  const showWholesale = deskMode === 'brokerage';
  const [dossier, setDossier] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [showFlagged, setShowFlagged] = useState(false);

  useEffect(() => {
    // Clear first, so one site's details never sit under another site's buttons
    setDossier(null);
    if (!selectedFacilityId) return undefined;
    let current = true;
    setLoading(true);
    setError(null);
    setShowFlagged(false);
    api
      .getFacility(selectedFacilityId, { includeWholesale: showWholesale })
      .then((res) => current && setDossier(res))
      .catch((err) => current && setError(err.message))
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [selectedFacilityId, showWholesale]);

  if (!selectedFacilityId) return null;

  const fac = dossier?.facility;
  const prov = dossier?.provider;
  const liveOverlay = dossier?.live_overlay || null;
  const clean = dossier?.clean_offerings || [];
  const flagged = dossier?.flagged_offerings || [];
  const timelines = dossier?.timelines || [];
  const chips = dossier?.chip_quantities || [];
  const coLocated = dossier?.co_located_facilities || [];

  const inShortlist = shortlistIds.includes(selectedFacilityId);
  const latency = latencyNote(latencyHub, fac);
  const bm = fac ? getBucketMeta(fac.supply_bucket) : null;
  const precMeta = fac
    ? PRECISION_LABELS[fac.coord_precision] || {
        label: fac.coord_precision || 'Unknown Precision',
        tone: 'text-muted border-hairline bg-obsidian',
      }
    : null;

  const powerPct =
    fac && fac.energized_mw != null && fac.peak_planned_mw != null && fac.peak_planned_mw > 0
      ? Math.min(100, Math.round((fac.energized_mw / fac.peak_planned_mw) * 100))
      : fac && fac.energized_mw != null && fac.energized_mw > 0
      ? 100
      : 0;

  const rampData = timelines.map((t) => ({
    date: String(t.date || '').slice(0, 7),
    it_mw: t.it_power_mw != null ? Number(t.it_power_mw) : null,
    power_mw: t.power_mw != null ? Number(t.power_mw) : null,
    h100e_k: t.h100_equivalents != null ? Math.round(Number(t.h100_equivalents) / 1000) : null,
    status: t.construction_status,
  }));

  const complianceTags = (fac?.compliance_tags || '')
    .split(';')
    .map((s) => s.trim())
    .filter(Boolean);

  return (
    <aside aria-label="Facility dossier" className="fixed bottom-8 right-0 top-14 z-30 flex w-full max-w-[460px] flex-col border-l border-hairline bg-panel/98 shadow-panel backdrop-blur-lg">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-hairline bg-elevated/90 px-4 py-3.5">
        <div className="min-w-0">
          {fac ? (
            <>
              <div className="flex flex-wrap items-center gap-1.5 mb-1">
                <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${bm.bgClass}`}>
                  <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: bm.color }} />
                  {bm.label}
                </span>
                <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] ${precMeta.tone}`}>
                  <MapPin className="h-2.5 w-2.5" />
                  {precMeta.label}
                </span>
                {fac.is_matchable === 0 && (
                  <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 font-mono text-[10px] text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300">
                    Intel Only
                  </span>
                )}
              </div>
              <h2 className="font-display text-base font-semibold leading-snug text-ivory">
                {fac.site_name}
              </h2>
              <div className="mt-0.5 text-xs text-muted">
                {fac.provider_name} · {fac.city_or_region ? `${fac.city_or_region}, ` : ''}
                {fac.country}
              </div>
            </>
          ) : (
            <div className="text-sm text-muted">{error ? 'Dossier unavailable' : 'Loading Facility Dossier...'}</div>
          )}
        </div>
        <button
          onClick={() => setSelectedFacilityId(null)}
          aria-label="Close dossier"
          className="rounded-lg border border-hairline p-1.5 text-muted hover:text-ivory"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {loading && <div className="py-10 text-center text-xs text-muted">Loading verified telemetry...</div>}
        {error && (
          <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
            {error}
          </div>
        )}

        {fac && !loading && (
          <>
            {/* Quick Actions */}
            <div className="flex items-center gap-2">
              {fac.supply_bucket !== 'captive_intel' && (
                <button
                  onClick={() => toggleShortlist(fac.facility_id)}
                  className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg border px-3 py-2 text-xs font-semibold transition-colors ${
                    inShortlist
                      ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/50 dark:bg-emerald-500/20 dark:text-emerald-300'
                      : 'border-transparent bg-ctaBg text-ctaFg hover:opacity-90'
                  }`}
                >
                  {inShortlist ? <Check className="h-3.5 w-3.5" /> : <Plus className="h-3.5 w-3.5" />}
                  <span>{inShortlist ? 'In Shortlist (Compare)' : 'Add to Shortlist'}</span>
                </button>
              )}
              {fac.official_url && (
                <a
                  href={fac.official_url}
                  target="_blank"
                  rel="noreferrer"
                  className="flex items-center gap-1 rounded-lg border border-hairline bg-obsidian px-3 py-2 text-xs text-ivory hover:border-champagne/50 hover:text-champagne"
                >
                  <span>Source</span>
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>

            {/* Partner-Verified Live Banner (Module 2B) */}
            {liveOverlay && (
              <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3.5 text-xs space-y-2 dark:border-emerald-500/40 dark:bg-emerald-500/10">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-900 dark:text-emerald-300">
                    <BadgeCheck className="h-4 w-4" />
                    Partner-Verified Live
                  </span>
                  <span className="font-mono text-[10px] text-emerald-800 dark:text-emerald-400">
                    Approved {String(liveOverlay.approved_at || '').slice(0, 10)}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div>
                    <div className="text-[10px] text-emerald-800/80 dark:text-emerald-300/70">Live GPU Block</div>
                    <div className="font-mono font-semibold text-emerald-950 dark:text-emerald-100">
                      {liveOverlay.available_gpu_count}× {liveOverlay.available_gpu_model}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-emerald-800/80 dark:text-emerald-300/70">
                      {showWholesale ? 'Wholesale Rate (Internal)' : 'Rate'}
                    </div>
                    <div className="font-mono font-semibold text-emerald-950 dark:text-emerald-100">
                      {showWholesale && liveOverlay.wholesale_usd_hr != null
                        ? formatRate(liveOverlay.wholesale_usd_hr)
                        : 'Enterprise Quote'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-emerald-800/80 dark:text-emerald-300/70">Handover SLA</div>
                    <div className="font-mono text-emerald-950 dark:text-emerald-100">
                      {liveOverlay.handover_weeks != null ? `${liveOverlay.handover_weeks} wks` : 'Confirm SLA'}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] text-emerald-800/80 dark:text-emerald-300/70">Interconnect</div>
                    <div className="text-emerald-950 dark:text-emerald-100">
                      {formatInterconnect(liveOverlay.interconnect_confirmed)}
                    </div>
                  </div>
                </div>
                {liveOverlay.evidence_url && (
                  <a
                    href={liveOverlay.evidence_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-800 underline dark:text-emerald-300"
                  >
                    Verification Evidence <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            )}

            {/* Power Reality Bar */}
            <div className="rounded-xl border border-hairline bg-obsidian/80 p-3.5">
              <div className="mb-2 flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
                  <Zap className="h-3.5 w-3.5 text-champagne" />
                  Power Reality Bar
                </span>
                <span className="font-mono text-[10px] text-muted">{fac.facility_id}</span>
              </div>
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <div className="text-[10px] uppercase text-muted">Energized Live</div>
                  <div className={`font-mono text-sm font-semibold tabular-nums ${fac.energized_mw === 0 ? 'text-amber-700 dark:text-amber-400' : 'text-emerald-700 dark:text-emerald-400'}`}>
                    {fac.energized_mw != null ? formatMw(fac.energized_mw) : 'Undisclosed'}
                  </div>
                </div>
                <div>
                  <div className="text-[10px] uppercase text-muted">Peak Planned</div>
                  <div className="font-mono text-sm font-semibold tabular-nums text-champagne">
                    {fac.peak_planned_mw != null ? formatMw(fac.peak_planned_mw) : 'Undisclosed'}
                  </div>
                </div>
              </div>
              {fac.energized_mw != null || fac.peak_planned_mw != null ? (
                <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-elevated">
                  <div
                    className={`h-full rounded-full transition-all ${fac.energized_mw === 0 ? 'bg-amber-500/40' : 'bg-gradient-to-r from-emerald-500 to-champagne'}`}
                    style={{ width: `${powerPct}%` }}
                  />
                </div>
              ) : (
                <div className="mt-2 rounded border border-hairline bg-panel px-2.5 py-1.5 text-[11px] text-muted">
                  Undisclosed / {fac.status || 'Tier III Operational'} — confirm dedicated MW via Blind RFQ.
                </div>
              )}
              <div className="mt-2 flex items-center justify-between text-[11px] text-muted">
                <span>Status: <span className="text-ivory">{fac.status}</span></span>
                {fac.next_expansion_date && (
                  <span className="font-mono text-champagne">Next: {fac.next_expansion_date}</span>
                )}
              </div>
            </div>

            {/* Co-located Sibling Sites */}
            {coLocated.length > 0 && (
              <div className="rounded-xl border border-champagne/30 bg-champagne/5 p-3">
                <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-champagne">
                  Also at This Exact Metro Coordinate ({coLocated.length})
                </div>
                <div className="space-y-1">
                  {coLocated.map((sib) => (
                    <button
                      key={sib.facility_id}
                      onClick={() => focusFacility(sib.facility_id)}
                      className="flex w-full items-center justify-between rounded-lg border border-hairline bg-obsidian/80 px-2.5 py-1.5 text-left text-xs hover:border-champagne/50"
                    >
                      <span className="truncate text-ivory">{sib.site_name}</span>
                      <span className="ml-2 shrink-0 font-mono text-[10px] text-champagne">
                        {sib.facility_id}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Technical Specs & Provider HQ */}
            <div className="rounded-xl border border-hairline bg-obsidian/80 p-3.5 space-y-2.5 text-xs">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-muted flex items-center gap-1.5">
                <Cpu className="h-3.5 w-3.5 text-champagne" />
                Site Specs &amp; Provenance
              </div>
              <SpecRow label="GPU Portfolio" value={fac.gpu_models || 'Undisclosed'} />
              <SpecRow label="Cooling" value={fac.cooling_info || 'Undisclosed'} />
              <SpecRow label="Fabric / Storage" value={fac.fabric_and_storage || 'Confirm via RFQ'} />
              <SpecRow label="Pricing Model" value={fac.pricing_model || 'Enterprise Quote'} />
              {prov?.hq_display && <SpecRow label="Provider HQ" value={prov.hq_display} />}
              <SpecRow
                label="Coordinates"
                value={`${Number(fac.lat).toFixed(4)}, ${Number(fac.lng).toFixed(4)}`}
                mono
              />
              {latency && <SpecRow label="Fibre Latency" value={latency} />}
              {fac.current_capex_usd_b != null && (
                <SpecRow label="CapEx (2025 USD)" value={`$${Number(fac.current_capex_usd_b).toFixed(2)}B`} mono />
              )}
              {fac.tenant_users && <SpecRow label="Known Tenants" value={fac.tenant_users} />}
              {complianceTags.length > 0 && (
                <div className="pt-1">
                  <div className="mb-1 flex items-center gap-1 text-[10px] uppercase text-muted">
                    <ShieldCheck className="h-3 w-3 text-emerald-700 dark:text-emerald-400" />
                    Compliance &amp; Sovereignty Tags
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {complianceTags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded border border-emerald-300 bg-emerald-50 px-2 py-0.5 font-mono text-[10px] text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300"
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* Epoch AI 2018-2030 Ramp Chart */}
            <div className="rounded-xl border border-hairline bg-obsidian/80 p-3.5">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">
                  Epoch AI Ramp Schedule (2018–2030)
                </span>
                <span className="font-mono text-[10px] text-champagne">
                  {rampData.length} milestones
                </span>
              </div>
              {rampData.length > 0 ? (
                <div className="h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={rampData} margin={{ top: 6, right: 6, left: -18, bottom: 0 }}>
                      <defs>
                        <linearGradient id="mwRamp" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor="#D6B472" stopOpacity={0.45} />
                          <stop offset="95%" stopColor="#D6B472" stopOpacity={0.02} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid stroke={isDark ? '#2A2622' : '#E2E8F0'} strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="date" stroke={isDark ? '#A8A29E' : '#475569'} fontSize={10} />
                      <YAxis stroke={isDark ? '#A8A29E' : '#475569'} fontSize={10} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: isDark ? '#161412' : '#FFFFFF',
                          borderColor: isDark ? '#2A2622' : '#E2E8F0',
                          borderRadius: '8px',
                          fontSize: '11px',
                          color: isDark ? '#F5F2EB' : '#0F172A',
                        }}
                      />
                      <Area
                        type="monotone"
                        dataKey="it_mw"
                        name="IT Power (MW)"
                        stroke="#D6B472"
                        strokeWidth={2}
                        fill="url(#mwRamp)"
                        connectNulls
                      />
                      <Area
                        type="monotone"
                        dataKey="h100e_k"
                        name="H100e (K)"
                        stroke="#10B981"
                        strokeWidth={1.5}
                        fill="transparent"
                        connectNulls
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <p className="text-[11px] text-muted">
                  No Epoch AI historical ramp series published for this site.
                </p>
              )}
            </div>

            {/* Chip Quantities Telemetry (Epoch) */}
            {chips.length > 0 && (
              <div className="rounded-xl border border-hairline bg-obsidian/80 p-3.5">
                <div className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted">
                  Verified Chip Quantities ({chips.length})
                </div>
                <div className="space-y-1.5 text-[11px]">
                  {chips.slice(0, 8).map((c, idx) => (
                    <div
                      key={`${c.date}-${c.chip_type}-${idx}`}
                      className="flex items-center justify-between border-b border-hairline/50 pb-1 last:border-0"
                    >
                      <span className="text-ivory">
                        {c.chip_type}{' '}
                        <span className="font-mono text-[10px] text-muted">({c.date})</span>
                      </span>
                      <span className="font-mono font-semibold text-champagne tabular-nums">
                        {c.number_of_units != null
                          ? Number(c.number_of_units).toLocaleString()
                          : 'Undisclosed'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Verified Clean Pricing Table */}
            <div className="rounded-xl border border-hairline bg-obsidian/80 p-3.5">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-muted">
                  Verified Live GPU Pricing (Clean)
                </span>
                <span className="font-mono text-[10px] text-emerald-700 dark:text-emerald-400">
                  {clean.length} clean rows
                </span>
              </div>
              {clean.length > 0 ? (
                <div className="max-h-60 overflow-y-auto">
                  <table className="w-full text-left text-[11px]">
                    <thead className="sticky top-0 bg-elevated text-[10px] uppercase text-muted">
                      <tr>
                        <th className="px-2 py-1.5">GPU</th>
                        <th className="px-2 py-1.5">Tier</th>
                        <th className="px-2 py-1.5 text-right">$/hr</th>
                        <th className="px-2 py-1.5">Fabric</th>
                        <th className="px-2 py-1.5">Link</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-hairline/50">
                      {clean.map((o) => (
                        <tr key={o.offering_id} className="hover:bg-elevated/40">
                          <td className="px-2 py-1.5 font-mono text-ivory">{o.gpu_label}</td>
                          <td className="px-2 py-1.5 text-muted">
                            {COMMITMENT_LABELS[o.commitment_tier] || o.commitment_tier}
                          </td>
                          <td className="px-2 py-1.5 text-right font-mono font-semibold text-champagne tabular-nums">
                            {formatRate(o.usd_per_gpu_hour)}
                          </td>
                          <td className="px-2 py-1.5">
                            <span
                              className={`rounded border px-1 py-0.5 text-[9px] ${
                                o.interconnect === 'unverified_confirm_rfq'
                                  ? 'border-hairline bg-panel text-muted'
                                  : 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300'
                              }`}
                            >
                              {formatInterconnect(o.interconnect)}
                            </span>
                          </td>
                          <td className="px-2 py-1.5">
                            {o.source_url ? (
                              <a
                                href={o.source_url}
                                target="_blank"
                                rel="noreferrer"
                                className="text-champagne hover:underline"
                              >
                                <ExternalLink className="h-3 w-3" />
                              </a>
                            ) : (
                              '—'
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="rounded border border-hairline bg-panel px-2.5 py-2 text-[11px] text-muted">
                  Enterprise Quote — no public hourly cloud price published in American Compute (request via Blind RFQ).
                </div>
              )}

              {/* Collapsible Flagged Outliers */}
              {flagged.length > 0 && (
                <div className="mt-3 border-t border-hairline pt-2">
                  <button
                    onClick={() => setShowFlagged((v) => !v)}
                    className="flex w-full items-center justify-between text-[11px] font-medium text-amber-800 hover:text-amber-900 dark:text-amber-300 dark:hover:text-amber-200"
                  >
                    <span className="flex items-center gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5" />
                      Flagged Outliers ({flagged.length}) — Excluded from TCO
                    </span>
                    {showFlagged ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                  </button>
                  {showFlagged && (
                    <div className="mt-2 space-y-1.5">
                      {flagged.map((o) => (
                        <div
                          key={o.offering_id}
                          title={o.flag_reason || 'Flagged outlier'}
                          className="rounded-lg border border-amber-300 bg-amber-50 p-2 text-[10px] dark:border-amber-500/30 dark:bg-amber-500/10"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-mono font-semibold text-amber-900 dark:text-amber-200">
                              {o.gpu_label} · {COMMITMENT_LABELS[o.commitment_tier] || o.commitment_tier}
                            </span>
                            <span className="font-mono text-amber-800 dark:text-amber-300">
                              {formatRate(o.usd_per_gpu_hour)}
                            </span>
                          </div>
                          <div className="mt-0.5 text-amber-800/90 dark:text-amber-200/80">{o.flag_reason}</div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="text-[10px] text-muted">
                Source: <span className="text-ivory">{fac.data_source}</span> · Verified:{' '}
                <span className="font-mono">{fac.verified_date || '—'}</span>
              </div>
              {isOps && fac.supply_bucket !== 'captive_intel' && (
                <a
                  href={`/partner-claim?facility_id=${encodeURIComponent(fac.facility_id)}`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
                >
                  <BadgeCheck className="h-3.5 w-3.5" />
                  Claim / List Capacity
                </a>
              )}
            </div>
          </>
        )}
      </div>
    </aside>
  );
}

function SpecRow({ label, value, mono = false }) {
  return (
    <div className="flex justify-between gap-3 border-b border-hairline/40 pb-1.5 last:border-0 last:pb-0">
      <span className="shrink-0 text-muted">{label}</span>
      <span className={`text-right text-ivory ${mono ? 'font-mono text-[11px] tabular-nums' : ''}`}>
        {value}
      </span>
    </div>
  );
}
