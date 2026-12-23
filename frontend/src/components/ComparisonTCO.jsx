import React, { useEffect, useMemo, useState } from 'react';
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
import { AlertTriangle, Briefcase, Download, FileText, Plus, Share2, ShieldAlert, Trash2, Users } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import {
  COMMITMENT_LABELS,
  formatInr,
  formatInrCr,
  formatInterconnect,
  formatMw,
  formatRate,
  formatUsd,
  getBucketMeta,
} from '../utils/formatters';
import legendText from './legendText';
import { buildBrokerageScenario } from '../utils/brokerage';
import BlindRFQDealRoom from './BlindRFQDealRoom';
import ShareDialog from './ShareDialog';
import SampleTag from './SampleTag';
import SovereigntyScorecard, { sovereigntyDefaults } from './SovereigntyScorecard';

const GPU_OPTIONS = [
  'B300',
  'GB300',
  'B200',
  'GB200',
  'H200',
  'GH200',
  'H100 SXM',
  'H100 PCIe / NVL',
  'MI355X',
  'MI350X',
  'MI325X',
  'MI300X',
  'A100 80GB',
  'A100 40GB',
  'L40S',
];
const MIN_COUNT_SLIDER_MAX = 1024;
const MIN_TERM_SLIDER_MAX = 60;
// Used only when no client brief is active: nothing is assumed about compliance or residency
const NO_BRIEF_TIMELINE_WEEKS = 13;

// ESDS's own rate is what a client pays, never a partner's wholesale cost
const partnerRate = ({ pricing }) => (pricing.price_source === 'esds_rate_card' ? null : pricing.usd_per_gpu_hour);

const FALLBACK_DEFAULT_SHORTLIST = ['ESDS_002', 'IND_001', 'IND_003', 'IND_006'];

export default function ComparisonTCO() {
  const {
    shortlistIds,
    setShortlistIds,
    toggleShortlist,
    activeMatch,
    setBriefModalOpen,
    brokerageSeedRate,
    setBrokerageSeedRate,
    deskMode,
    setDeskMode,
    brokerageDesk,
    updateBrokerageDesk,
    clientRateEnabled,
    setClientRateEnabled,
    showToast,
    theme,
  } = useAtlas();
  const isDark = theme === 'dark';

  const brief = activeMatch?.spec || null;

  const [comparison, setComparison] = useState(null);
  const [compareError, setCompareError] = useState(null);
  const [loading, setLoading] = useState(false);

  const [gpuLabel, setGpuLabel] = useState(activeMatch?.sizing?.selected_gpu || 'B300');
  const [gpuCount, setGpuCount] = useState(activeMatch?.sizing?.gpu_count || 64);
  const [contractMonths, setContractMonths] = useState(brief?.contract_months || 36);
  const [countMax, setCountMax] = useState(MIN_COUNT_SLIDER_MAX);
  const [termMax, setTermMax] = useState(MIN_TERM_SLIDER_MAX);
  const [storageNetPct, setStorageNetPct] = useState(brief?.storage_network_uplift_pct ?? 12);
  const [aiopsPct, setAiopsPct] = useState(brief?.managed_aiops_pct ?? 8);
  const [exporting, setExporting] = useState(null); // null | 'boq' | 'pdf'
  const [sovereignty, setSovereignty] = useState(() => sovereigntyDefaults(brief));
  const [rfqQuestions, setRfqQuestions] = useState([]);

  const [brokerageResult, setBrokerageResult] = useState(null);
  const [simulating, setSimulating] = useState(false);

  // Set the cluster exactly as given, widening the sliders instead of cutting the value
  const applyCluster = ({ gpu, count, months }) => {
    if (gpu) setGpuLabel(gpu);
    if (count) {
      setGpuCount(count);
      setCountMax(Math.max(MIN_COUNT_SLIDER_MAX, count));
    }
    if (months) {
      setContractMonths(months);
      setTermMax(Math.max(MIN_TERM_SLIDER_MAX, months));
    }
  };

  // Sync defaults when user runs a new match
  useEffect(() => {
    if (!activeMatch?.sizing) return;
    applyCluster({
      gpu: activeMatch.sizing.selected_gpu,
      count: activeMatch.sizing.gpu_count,
      months: activeMatch.spec?.contract_months,
    });
    setStorageNetPct(activeMatch.spec?.storage_network_uplift_pct ?? 12);
    setAiopsPct(activeMatch.spec?.managed_aiops_pct ?? 8);
    setSovereignty(sovereigntyDefaults(activeMatch.spec));
  }, [activeMatch]);

  // Consume 1-click "Load into Brokerage Desk" seed from BlindRFQDealRoom
  useEffect(() => {
    if (brokerageSeedRate?.rate) {
      updateBrokerageDesk({
        wholesaleRate: String(brokerageSeedRate.rate),
        sourceLabel: `RFQ Quote — ${brokerageSeedRate.providerName || 'Partner'}`,
      });
      applyCluster({
        gpu: brokerageSeedRate.gpuLabel,
        count: brokerageSeedRate.gpuCount,
        months: brokerageSeedRate.contractMonths,
      });
      setDeskMode('brokerage');
      setBrokerageSeedRate(null);
    }
  }, [brokerageSeedRate, setBrokerageSeedRate, setDeskMode, updateBrokerageDesk]);

  const currentBrokerageScenario = useMemo(
    () => buildBrokerageScenario(brokerageDesk, { gpuLabel, gpuCount, contractMonths }),
    [brokerageDesk, gpuLabel, gpuCount, contractMonths]
  );
  const activeScenario =
    deskMode === 'brokerage' || clientRateEnabled ? currentBrokerageScenario : null;

  // One set of brief fields for the comparison, the BoQ and the Blind RFQ
  const briefFields = useMemo(
    () => ({
      brief_id: activeMatch?.brief_id || null,
      gpu_label: gpuLabel,
      gpu_count: gpuCount,
      contract_months: contractMonths,
      timeline_weeks: brief?.timeline_weeks ?? NO_BRIEF_TIMELINE_WEEKS,
      storage_network_uplift_pct: storageNetPct,
      managed_aiops_pct: aiopsPct,
      client_name: activeMatch?.client_name || 'Confidential Enterprise Client',
      is_confidential: activeMatch?.is_confidential ?? true,
      compliance_required: brief?.compliance_required ?? [],
      workload_type: brief?.workload_type ?? 'pre_training',
      model_params_b: brief?.model_params_b ?? 70,
      concurrent_users: brief?.concurrent_users ?? 1000,
      precision: brief?.precision ?? 'bf16',
      ownership_mode: brief?.ownership_mode ?? 'either',
      target_region: brief?.target_region ?? null,
      residency_country: brief?.residency_country ?? null,
      include_depin: brief?.include_depin ?? false,
      include_consumer: brief?.include_consumer ?? false,
    }),
    [activeMatch, brief, gpuLabel, gpuCount, contractMonths, storageNetPct, aiopsPct]
  );

  const compareRequest = useMemo(
    () =>
      shortlistIds.length
        ? {
            ...briefFields,
            facility_ids: shortlistIds,
            view: deskMode,
            brokerage_scenario: activeScenario,
          }
        : null,
    [briefFields, shortlistIds, deskMode, activeScenario]
  );

  // All prices, totals and scores come from the match engine. Debounced for the sliders.
  useEffect(() => {
    if (!compareRequest) {
      setComparison(null);
      setCompareError(null);
      setLoading(false);
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    const timer = window.setTimeout(() => {
      api
        .compareEvaluate(compareRequest)
        .then((res) => {
          if (cancelled) return;
          setComparison(res);
          setCompareError(null);
        })
        .catch((err) => {
          if (cancelled) return;
          setComparison(null);
          setCompareError(err.message);
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [compareRequest]);

  // Never show rows from the other view: brokerage rows contain wholesale rates
  const visible = comparison?.view === deskMode ? comparison : null;
  const rows = visible?.rows || [];
  const unavailableIds = visible?.unavailable_facility_ids || [];
  const availableIds = shortlistIds.filter((id) => !unavailableIds.includes(id));

  const toMillions = (usd) => (usd != null ? Number((usd / 1_000_000).toFixed(2)) : null);
  const chartData = rows.map(({ match }) => ({
    name: `${match.provider_name.replace('Software Solution', '').trim().slice(0, 18)}${match.pricing.is_sample ? ' (SAMPLE)' : ''}`,
    onDemandM: toMillions(match.tco.total_on_demand_usd),
    reservedM: toMillions(match.tco.total_rental_usd),
    turnkeyM: toMillions(match.tco.turnkey_total_usd),
  }));

  const delayCount = rows.filter(({ match }) => match.tco.delay_risk_active).length;
  const showsSamples = rows.some(({ match }) => match.pricing.is_sample);
  const showsClientRates = rows.some(({ match }) => match.pricing.price_source === 'esds_client_rate');

  // Call backend /api/brokerage/simulate so UI and Excel Sheet 4 share one source of truth
  useEffect(() => {
    if (!currentBrokerageScenario || deskMode !== 'brokerage') return;
    let cancelled = false;
    const t = window.setTimeout(() => {
      setSimulating(true);
      api
        .simulateBrokerage(currentBrokerageScenario)
        .then((res) => {
          if (!cancelled) setBrokerageResult(res);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setSimulating(false);
        });
    }, 100);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
    };
  }, [currentBrokerageScenario, deskMode]);

  const brokerageChartData = useMemo(() => {
    if (!brokerageResult) return [];
    return [
      {
        name: `${gpuCount}× ${gpuLabel} (${contractMonths}m)`,
        wholesaleM: Number((brokerageResult.wholesale_total_usd / 1_000_000).toFixed(2)),
        swarajM: Number(
          (
            (brokerageResult.swaraj_cloud_usd +
              brokerageResult.swaraj_bodhi_usd +
              brokerageResult.managed_security_usd +
              brokerageResult.fx_hedge_usd) /
            1_000_000
          ).toFixed(2)
        ),
        spreadM: Number((brokerageResult.spread_usd / 1_000_000).toFixed(2)),
      },
    ];
  }, [brokerageResult, gpuCount, gpuLabel, contractMonths]);

  const handleLoadFromShortlist = (match) => {
    updateBrokerageDesk({
      wholesaleRate: String(match.pricing.usd_per_gpu_hour),
      sourceLabel:
        match.pricing.price_source === 'partner_verified_live'
          ? `Partner-Verified Live — ${match.provider_name}`
          : `Clean Price — ${match.provider_name}`,
    });
  };

  const { isDemo } = useAuth();
  const [shareOpen, setShareOpen] = useState(false);
  const proposalFields = {
    ...briefFields,
    facility_ids: availableIds,
    target_residency: sovereignty.target,
    sector: sovereignty.sector,
    include_esds_wrapper: sovereignty.wrapper,
    brokerage_scenario: activeScenario,
  };

  const handleExport = async () => {
    if (!availableIds.length) return;
    setExporting('boq');
    try {
      const includeBrokerage = deskMode === 'brokerage' && currentBrokerageScenario != null;
      await api.exportBOQ({
        ...briefFields,
        facility_ids: availableIds,
        anonymized_code: includeBrokerage ? 'ESDS-INTERNAL-BOQ-MARGIN' : 'ESDS-BOQ-EXPORT',
        brokerage_scenario: activeScenario,
        include_internal_sheet: includeBrokerage,
        reveal_partner_names: brokerageDesk.revealPartners,
        brokerage_items: includeBrokerage
          ? rows.map(({ match }) => ({
              provider_name: match.provider_name,
              site_name: match.site_name,
              wholesale_usd_hr: partnerRate(match),
            }))
          : null,
      });
      showToast(
        includeBrokerage
          ? 'Downloaded 4-sheet Internal BoQ + Margin (.xlsx)'
          : 'Downloaded client-safe 3-sheet Commercial BoQ (.xlsx)',
        'success'
      );
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setExporting(null);
    }
  };

  const handleExportProposal = async () => {
    if (!availableIds.length) return;
    const internal = deskMode === 'brokerage';
    setExporting('pdf');
    try {
      await api.exportProposal({
        ...proposalFields,
        include_internal_margin: internal,
        reveal_partner_names: internal || brokerageDesk.revealPartners,
      });
      showToast(
        internal ? 'Downloaded internal proposal with margin page (.pdf)' : 'Downloaded client proposal (.pdf)',
        'success'
      );
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-obsidian p-4 lg:p-6 space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ivory">
            Comparison Matrix, 3-Yr TCO Simulator &amp; Blind RFQ Deal Room
          </h1>
          <p className="mt-1 text-xs text-muted">
            Side-by-side comparison of 2–5 shortlisted facilities using clean pricing only (68 outliers excluded).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Segmented Client View vs ESDS Brokerage Desk Toggle */}
          <div className="flex items-center rounded-lg border border-hairline bg-panel p-0.5">
            <button
              onClick={() => setDeskMode('client')}
              className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
                deskMode === 'client'
                  ? 'bg-ctaBg text-ctaFg'
                  : 'text-muted hover:text-ivory'
              }`}
            >
              <Users className="h-3.5 w-3.5" />
              <span>Client View</span>
            </button>
            <button
              onClick={() => setDeskMode('brokerage')}
              className={`flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
                deskMode === 'brokerage'
                  ? 'bg-amber-600 text-white dark:bg-champagne dark:text-obsidian'
                  : 'text-muted hover:text-ivory'
              }`}
            >
              <Briefcase className="h-3.5 w-3.5" />
              <span>ESDS Brokerage Desk (Internal)</span>
            </button>
          </div>

          {shortlistIds.length === 0 && (
            <button
              onClick={() => setShortlistIds(FALLBACK_DEFAULT_SHORTLIST)}
              className="flex items-center gap-1.5 rounded-lg border border-champagne/40 bg-champagne/10 px-3 py-2 text-xs font-medium text-champagne hover:bg-champagne/20"
            >
              <Plus className="h-3.5 w-3.5" /> Load Sample India Shortlist (4)
            </button>
          )}
          <button
            disabled={
              !availableIds.length ||
              exporting != null ||
              loading ||
              !visible ||
              (deskMode === 'brokerage' && !currentBrokerageScenario)
            }
            onClick={handleExportProposal}
            className="flex items-center gap-1.5 rounded-lg border border-champagne/50 bg-champagne/10 px-4 py-2 text-xs font-semibold text-champagne hover:bg-champagne/20 disabled:opacity-50"
          >
            <FileText className="h-3.5 w-3.5" />
            <span>
              {exporting === 'pdf'
                ? 'Generating .pdf...'
                : deskMode === 'brokerage'
                ? 'Export Internal Proposal (.pdf)'
                : 'Export Executive Proposal (.pdf)'}
            </span>
          </button>
          <button
            disabled={!availableIds.length || exporting != null || loading || !visible}
            onClick={handleExport}
            className="flex items-center gap-1.5 rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:opacity-90 disabled:opacity-50 shadow-glow"
          >
            <Download className="h-3.5 w-3.5" />
            <span>
              {exporting === 'boq'
                ? 'Generating .xlsx...'
                : deskMode === 'brokerage'
                ? 'Export Internal BoQ + Margin (.xlsx)'
                : 'Export Commercial BoQ (.xlsx)'}
            </span>
          </button>
          {!isDemo && deskMode === 'client' && (
            <button
              disabled={!availableIds.length || loading || !visible}
              onClick={() => setShareOpen(true)}
              className="flex items-center gap-1.5 rounded-lg border border-hairline bg-panel px-4 py-2 text-xs font-semibold text-ivory hover:border-champagne disabled:opacity-50"
            >
              <Share2 className="h-3.5 w-3.5" />
              <span>Share with Client</span>
            </button>
          )}
          {shareOpen && (
            <ShareDialog
              proposal={proposalFields}
              boq={{ ...briefFields, facility_ids: availableIds, brokerage_scenario: activeScenario }}
              onClose={() => setShareOpen(false)}
              showToast={showToast}
            />
          )}
        </div>
      </div>

      {/* ESDS Brokerage Margin & SWARAJ Attach Simulator Panel */}
      {deskMode === 'brokerage' && (
        <section className="rounded-xl border border-amber-300 bg-panel p-4 space-y-4 dark:border-champagne/40">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline pb-3">
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1 rounded border border-red-300 bg-red-50 px-2 py-0.5 font-mono text-[10px] font-bold uppercase text-red-800 dark:border-red-500/40 dark:bg-red-500/15 dark:text-red-300">
                <ShieldAlert className="h-3 w-3" /> Internal Only
              </span>
              <h2 className="font-display text-sm font-semibold text-ivory">
                ESDS Brokerage Margin &amp; SWARAJ Stack Attach Simulator
              </h2>
            </div>
            <span className="text-[11px] text-muted">
              Source: <strong className="text-ivory">{brokerageDesk.sourceLabel}</strong> · Exact engine math synced to Excel Sheet 4
            </span>
          </div>

          {/* Controls */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="lg:col-span-4 space-y-3">
              <div className="grid grid-cols-2 gap-2.5">
                <label className="space-y-1">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                    Wholesale ($/GPU-hr)
                  </span>
                  <input
                    type="number"
                    step="0.01"
                    min="0.05"
                    max="100"
                    value={brokerageDesk.wholesaleRate}
                    onChange={(e) => {
                      updateBrokerageDesk({ wholesaleRate: e.target.value, sourceLabel: 'Manual Edit' });
                    }}
                    className="h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 font-mono text-sm font-semibold text-ivory focus:border-champagne/60 focus:outline-none"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                    FX Rate (₹ / USD)
                  </span>
                  <input
                    type="number"
                    step="0.5"
                    min="1"
                    value={brokerageDesk.fxRate}
                    onChange={(e) => updateBrokerageDesk({ fxRate: e.target.value, fxEdited: true })}
                    className="h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  />
                </label>
              </div>
              <label className="flex cursor-pointer items-start gap-2 text-[11px] text-ivory">
                <input
                  type="checkbox"
                  checked={brokerageDesk.revealPartners}
                  onChange={(e) => updateBrokerageDesk({ revealPartners: e.target.checked })}
                  className="mt-0.5 accent-emerald-600"
                />
                Name partners in client files (off: “Partner A”)
              </label>
              <SliderBox
                label="Wholesale Spread (% of Cost)"
                value={`+${brokerageDesk.spreadPct}%`}
                min={0}
                max={20}
                step={0.5}
                raw={brokerageDesk.spreadPct}
                onChange={(v) => updateBrokerageDesk({ spreadPct: v })}
              />
              {rows.some(({ match }) => partnerRate(match) != null) && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[10px] text-muted">Prefill from shortlist:</span>
                  {rows
                    .filter(({ match }) => partnerRate(match) != null)
                    .map(({ match }) => (
                      <button
                        key={match.facility_id}
                        onClick={() => handleLoadFromShortlist(match)}
                        className="rounded border border-hairline bg-obsidian px-2 py-0.5 font-mono text-[10px] text-ivory hover:border-champagne/60"
                      >
                        {match.provider_name.split(' ')[0]} ${match.pricing.usd_per_gpu_hour.toFixed(2)}
                      </button>
                    ))}
                </div>
              )}
            </div>

            <div className="lg:col-span-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <AttachToggle
                checked={brokerageDesk.swarajCloud}
                onChange={(v) => updateBrokerageDesk({ swarajCloud: v })}
                title="SWARAJ Portable Cloud"
                pct="+8%"
                desc="Multi-cloud orchestration"
              />
              <AttachToggle
                checked={brokerageDesk.swarajBodhi}
                onChange={(v) => updateBrokerageDesk({ swarajBodhi: v })}
                title="SWARAJ Bodhi AIOps"
                pct="+5%"
                desc="Observability & GPU healing"
              />
              <AttachToggle
                checked={brokerageDesk.managedSec}
                onChange={(v) => updateBrokerageDesk({ managedSec: v })}
                title="24×7 Managed Security"
                pct="+4%"
                desc="Hansa SIEM · Nandi PAM · Garuda"
              />
              <AttachToggle
                checked={brokerageDesk.fxHedge}
                onChange={(v) => updateBrokerageDesk({ fxHedge: v })}
                title="INR FX Hedge Buffer"
                pct="+3%"
                desc="Long-term INR billing shield"
              />
            </div>

            <div className="lg:col-span-4 h-44 w-full rounded-lg border border-hairline bg-obsidian p-2">
              {brokerageResult ? (
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={brokerageChartData} layout="vertical" margin={{ top: 8, right: 16, left: 4, bottom: 4 }}>
                    <CartesianGrid stroke={isDark ? '#2A2622' : '#E2E8F0'} strokeDasharray="3 3" horizontal={false} />
                    <XAxis type="number" stroke={isDark ? '#A8A29E' : '#475569'} fontSize={10} unit="M" />
                    <YAxis type="category" dataKey="name" stroke={isDark ? '#A8A29E' : '#475569'} fontSize={10} width={96} />
                    <Tooltip
                      formatter={(val) => `$${Number(val).toFixed(2)}M`}
                      contentStyle={{
                        backgroundColor: isDark ? '#161412' : '#FFFFFF',
                        borderColor: isDark ? '#2A2622' : '#E2E8F0',
                        borderRadius: '8px',
                        fontSize: '11px',
                        color: isDark ? '#F5F2EB' : '#0F172A',
                      }}
                    />
                    <Legend formatter={legendText} wrapperStyle={{ fontSize: '10px' }} />
                    <Bar dataKey="wholesaleM" name="Wholesale Cost ($M)" stackId="a" fill={isDark ? '#64748B' : '#475569'} radius={[0, 0, 0, 0]} />
                    <Bar dataKey="swarajM" name="SWARAJ + Ops ($M)" stackId="a" fill={isDark ? '#10B981' : '#059669'} />
                    <Bar dataKey="spreadM" name="Spread ($M)" stackId="a" fill={isDark ? '#D6B472' : '#D97706'} radius={[0, 4, 4, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <div className="flex h-full items-center justify-center text-xs text-muted">
                  Enter a valid wholesale rate to simulate margin.
                </div>
              )}
            </div>
          </div>

          {/* 4 KPI Cards */}
          {brokerageResult && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <MarginKpi
                label="Wholesale Cost"
                primary={formatUsd(brokerageResult.wholesale_total_usd, true)}
                sub={`${formatInrCr(brokerageResult.wholesale_total_inr_cr)} · ${brokerageResult.total_gpu_hours.toLocaleString()} hrs`}
              />
              <MarginKpi
                label="ESDS Margin / Uplift"
                primary={formatUsd(brokerageResult.total_uplift_usd, true)}
                sub={`${formatInrCr(brokerageResult.total_uplift_inr_cr)} · +${brokerageResult.total_markup_pct.toFixed(1)}% markup`}
                tone="emerald"
              />
              <MarginKpi
                label="Client Contract Value"
                primary={formatUsd(brokerageResult.client_total_usd, true)}
                sub={`${formatInrCr(brokerageResult.client_total_inr_cr)} · $${brokerageResult.effective_client_usd_hr.toFixed(4)}/hr (₹${brokerageResult.effective_client_inr_hr.toFixed(2)}/hr)`}
                tone="gold"
              />
              <MarginKpi
                label="Gross Margin %"
                primary={`${brokerageResult.gross_margin_pct.toFixed(2)}%`}
                sub={`Uplift ÷ Client Revenue ${simulating ? '· updating…' : ''}`}
                tone="emerald"
              />
            </div>
          )}
        </section>
      )}

      {/* Interactive TCO Sliders */}
      <div className="grid grid-cols-1 gap-4 rounded-xl border border-hairline bg-panel p-4 md:grid-cols-5">
        <div className="space-y-1.5">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-muted">Target GPU SKU</span>
          <select
            value={gpuLabel}
            onChange={(e) => setGpuLabel(e.target.value)}
            className="h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 font-mono text-xs text-ivory"
          >
            {(GPU_OPTIONS.includes(gpuLabel) ? GPU_OPTIONS : [gpuLabel, ...GPU_OPTIONS]).map((g) => (
              <option key={g} value={g}>{g}</option>
            ))}
          </select>
        </div>
        <SliderBox label="GPU Count" value={`${gpuCount.toLocaleString('en-US')} GPUs`} min={8} max={countMax} step={8} raw={gpuCount} onChange={setGpuCount} />
        <SliderBox label="Contract Term" value={`${contractMonths} mo`} min={12} max={termMax} step={6} raw={contractMonths} onChange={setContractMonths} />
        <SliderBox label="Storage / Net Uplift" value={`+${storageNetPct}%`} min={0} max={30} step={2} raw={storageNetPct} onChange={setStorageNetPct} />
        <SliderBox label="ESDS Managed AIOps" value={`+${aiopsPct}%`} min={0} max={25} step={1} raw={aiopsPct} onChange={setAiopsPct} />
      </div>

      {/* Power & Turnkey Summary Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-elevated/70 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-5">
          <span>
            Envelope: <strong className="font-mono text-emerald-700 dark:text-emerald-400">{visible ? `${visible.sizing.cluster_power_mw.toFixed(3)} MW` : '—'}</strong>
          </span>
          <span>
            Turnkey CapEx: <strong className="font-mono text-champagne">{turnkeyText(visible, 'turnkey_capex_usd')}</strong>
          </span>
          <span>
            {contractMonths}-Mo Colo OpEx: <strong className="font-mono text-ivory">{turnkeyText(visible, 'turnkey_colocation_opex_usd')}</strong>
          </span>
          <span>
            Total Build-to-Own: <strong className="font-mono text-ivory">{turnkeyText(visible, 'turnkey_total_usd')}</strong>
          </span>
        </div>
        {delayCount > 0 && (
          <div className="flex items-center gap-1.5 rounded border border-amber-300 bg-amber-50 px-2.5 py-1 text-[11px] text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300">
            <AlertTriangle className="h-3.5 w-3.5" />
            Cost-of-Delay warning active on {delayCount} pre-energized site(s)
          </div>
        )}
      </div>

      {shortlistIds.length === 0 ? (
        <div className="rounded-xl border border-dashed border-hairline bg-panel p-10 text-center space-y-3">
          <div className="font-display text-lg text-ivory">No Facilities Shortlisted Yet</div>
          <p className="text-xs text-muted">
            Click pins in the War Room to add up to 5 sites, run a Client Brief, or load the sample India shortlist above.
          </p>
          <button
            onClick={() => setBriefModalOpen(true)}
            className="rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover transition-colors"
          >
            Launch Client Brief Portal
          </button>
        </div>
      ) : compareError ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
          Could not evaluate the shortlist: {compareError}
        </div>
      ) : !visible ? (
        <div className="py-12 text-center text-xs text-muted">Evaluating shortlisted facilities...</div>
      ) : (
        <>
          {unavailableIds.length > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
              <span>
                No longer available and left out of this comparison: {unavailableIds.join(', ')}
              </span>
              <button
                onClick={() => setShortlistIds(availableIds)}
                className="rounded border border-amber-400 px-2 py-0.5 font-medium hover:bg-amber-100 dark:hover:bg-amber-500/20"
              >
                Remove from shortlist
              </button>
            </div>
          )}
          {showsSamples && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
              <SampleTag /> ESDS prices here are made up for the demo. They are also marked in the Excel and PDF files, and
              left out of files shared with a client.
            </div>
          )}
          {deskMode === 'client' && showsClientRates && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-hairline bg-elevated/70 px-3 py-2 text-xs text-ivory">
              <span>
                Partner-live sites show the ESDS client rate from your Brokerage Desk settings, here and in the client BoQ.
              </span>
              <button
                onClick={() => setClientRateEnabled(false)}
                className="rounded border border-hairline px-2 py-0.5 font-medium text-muted hover:text-ivory"
              >
                Show Enterprise Quote instead
              </button>
            </div>
          )}
          {deskMode === 'client' && brokerageDesk.revealPartners && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
              <span>Client files will name partners, so the client could contact them directly.</span>
              <button
                onClick={() => updateBrokerageDesk({ revealPartners: false })}
                className="rounded border border-amber-400 px-2 py-0.5 font-medium hover:bg-amber-100 dark:hover:bg-amber-500/20"
              >
                Hide partner names
              </button>
            </div>
          )}
          {/* Comparison Matrix */}
          <div className={`overflow-x-auto rounded-xl border border-hairline bg-panel ${loading ? 'opacity-60' : ''}`}>
            <table className="w-full min-w-[900px] text-left text-xs">
              <thead className="border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
                <tr>
                  <th className="px-3 py-2.5">Site / Provider</th>
                  <th className="px-3 py-2.5">Bucket</th>
                  <th className="px-3 py-2.5">Energized / Peak MW</th>
                  <th className="px-3 py-2.5">Fit Score</th>
                  <th className="px-3 py-2.5">Rate ({visible.sizing.selected_gpu})</th>
                  <th className="px-3 py-2.5">Interconnect</th>
                  <th className="px-3 py-2.5">{visible.contract_months}-Mo Rental</th>
                  <th className="px-3 py-2.5">Monthly Delay Cost</th>
                  <th className="px-3 py-2.5"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline/70">
                {rows.map(({ match: m, in_brief_scope: inScope, client_rate_usd_hr: clientRate }) => {
                  const bm = getBucketMeta(m.supply_bucket);
                  const isLive = m.pricing.price_source === 'partner_verified_live';
                  return (
                    <tr key={m.facility_id} className="hover:bg-elevated/40">
                      <td className="px-3 py-2.5">
                        <div className="font-semibold text-ivory">{m.site_name}</div>
                        <div className="text-[10px] text-muted">
                          {m.provider_name} · {m.country} · <span className="font-mono">{m.coord_precision}</span>
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={`rounded border px-2 py-0.5 text-[10px] font-medium ${bm.bgClass}`}>
                          {bm.short}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        <span className={m.energized_mw === 0 ? 'text-amber-700 dark:text-amber-400' : 'text-emerald-700 dark:text-emerald-400'}>
                          {formatMw(m.energized_mw)}
                        </span>
                        <span className="text-muted"> / {formatMw(m.peak_planned_mw)}</span>
                      </td>
                      <td className="px-3 py-2.5 font-mono font-bold text-champagne tabular-nums">
                        {m.fit_score.toFixed(1)}
                        {activeMatch && !inScope && (
                          <div className="font-sans text-[10px] font-normal text-amber-700 dark:text-amber-300">
                            Outside brief filters
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        {m.pricing.usd_per_gpu_hour != null ? (
                          <div>
                            <div className="flex items-center gap-1.5 font-semibold text-champagne">
                              {formatRate(m.pricing.usd_per_gpu_hour)} {m.pricing.is_sample && <SampleTag />}
                            </div>
                            {m.pricing.inr_per_gpu_hour != null && (
                              <div className="text-[10px] text-muted">{formatInr(m.pricing.inr_per_gpu_hour)} on the rate card</div>
                            )}
                            <div className="text-[10px] text-muted">
                              {COMMITMENT_LABELS[m.pricing.commitment_tier] || m.pricing.commitment_tier}
                              {isLive && ' · partner wholesale'}
                              {m.pricing.price_source === 'esds_client_rate' && ' · ESDS client rate'}
                            </div>
                            {isLive && clientRate != null && (
                              <div className="text-[10px] text-muted">Client rate {formatRate(clientRate)}</div>
                            )}
                          </div>
                        ) : (
                          <span className="text-muted">Enterprise Quote</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-muted">{formatInterconnect(m.pricing.interconnect)}</td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        {formatUsd(m.tco.total_rental_usd, true)}
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums">
                        {m.tco.delay_risk_active ? (
                          <span className="text-amber-700 dark:text-amber-400">{formatUsd(m.tco.cost_of_delay_monthly_usd)}/mo</span>
                        ) : (
                          <span className="text-emerald-700 dark:text-emerald-400">Ready</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <button
                          onClick={() => toggleShortlist(m.facility_id)}
                          className="rounded border border-hairline p-1.5 text-muted hover:text-red-400"
                          title="Remove from shortlist"
                          aria-label={`Remove ${m.site_name} from shortlist`}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Rent vs Build Chart */}
          <div className="rounded-xl border border-hairline bg-panel p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="font-display text-sm font-semibold text-ivory">
                  {contractMonths}-Month Rent vs. Turnkey Private Build Comparison ($ Millions)
                </h2>
                <p className="text-[11px] text-muted">
                  Rental bars use verified clean prices, and the ESDS rate card for ESDS sites. Unpriced providers need a Blind RFQ quote.
                </p>
              </div>
              <span className="rounded border border-hairline bg-obsidian px-2 py-1 font-mono text-[10px] text-muted">
                Commitment chain: 3yr+ → 2yr → 1yr → short → unspec → on-demand
              </span>
            </div>
            <div className="h-72 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 10, right: 20, left: 0, bottom: 8 }}>
                  <CartesianGrid stroke={isDark ? '#2A2622' : '#E2E8F0'} strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="name" stroke={isDark ? '#A8A29E' : '#475569'} fontSize={11} />
                  <YAxis stroke={isDark ? '#A8A29E' : '#475569'} fontSize={11} unit="M" />
                  <Tooltip
                    formatter={(val) => (val != null ? `$${val}M` : 'No verified rate')}
                    contentStyle={{
                      backgroundColor: isDark ? '#161412' : '#FFFFFF',
                      borderColor: isDark ? '#2A2622' : '#E2E8F0',
                      borderRadius: '8px',
                      fontSize: '12px',
                      color: isDark ? '#F5F2EB' : '#0F172A',
                    }}
                  />
                  <Legend formatter={legendText} wrapperStyle={{ fontSize: '11px', color: isDark ? '#A8A29E' : '#475569' }} />
                  <Bar dataKey="onDemandM" name="On-Demand Rental ($M)" fill="#EA580C" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="reservedM" name="Best Reserved Rental ($M)" fill={isDark ? '#10B981' : '#059669'} radius={[4, 4, 0, 0]} />
                  <Bar dataKey="turnkeyM" name="Turnkey Build CapEx+OpEx ($M)" fill={isDark ? '#D6B472' : '#B48A3E'} radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </>
      )}

      {visible && availableIds.length > 0 && (
        <SovereigntyScorecard
          facilityIds={rows.map(({ match }) => match.facility_id)}
          splitPlan={activeMatch?.split_plan}
          settings={sovereignty}
          onChange={(changes) => setSovereignty((prev) => ({ ...prev, ...changes }))}
          onAddToRfq={(questions) => {
            setRfqQuestions(questions);
            showToast(`Added ${questions.length} questions to the next Blind RFQ`, 'success');
          }}
        />
      )}

      {/* Blind RFQ Deal Room */}
      <BlindRFQDealRoom
        shortlistIds={availableIds}
        extraQuestions={rfqQuestions}
        onClearQuestions={() => setRfqQuestions([])}
        briefFields={briefFields}
        requiresFabric={visible?.sizing.requires_high_speed_fabric ?? true}
      />
    </div>
  );
}

function turnkeyText(comparison, field) {
  if (!comparison) return '—';
  return comparison[field] != null ? formatUsd(comparison[field]) : 'Undisclosed';
}

function AttachToggle({ checked, onChange, title, pct, desc }) {
  return (
    <label
      className={`flex cursor-pointer items-start gap-2 rounded-lg border p-2.5 transition-colors ${
        checked
          ? 'border-emerald-300 bg-emerald-50/70 dark:border-emerald-500/40 dark:bg-emerald-500/10'
          : 'border-hairline bg-obsidian/70 hover:bg-elevated/50'
      }`}
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => onChange(e.target.checked)}
        className="mt-0.5 accent-emerald-600"
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-1 text-[11px] font-semibold text-ivory">
          <span className="truncate">{title}</span>
          <span className="font-mono text-[10px] text-emerald-700 dark:text-emerald-300">{pct}</span>
        </div>
        <div className="text-[10px] text-muted">{desc}</div>
      </div>
    </label>
  );
}

function MarginKpi({ label, primary, sub, tone = 'default' }) {
  const valueClass =
    tone === 'emerald'
      ? 'text-emerald-700 dark:text-emerald-400'
      : tone === 'gold'
      ? 'text-amber-700 dark:text-champagne'
      : 'text-ivory';
  return (
    <div className="rounded-lg border border-hairline bg-obsidian p-3">
      <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={`mt-1 font-mono text-xl font-bold tabular-nums ${valueClass}`}>{primary}</div>
      <div className="mt-0.5 text-[10px] text-muted tabular-nums">{sub}</div>
    </div>
  );
}

function SliderBox({ label, value, min, max, step, raw, onChange }) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-[10px]">
        <span className="uppercase tracking-wider text-muted">{label}</span>
        <span className="font-mono font-semibold text-champagne tabular-nums">{value}</span>
      </div>
      <input
        type="range"
        className="atlas-slider w-full"
        min={min}
        max={max}
        step={step}
        value={raw}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </div>
  );
}
