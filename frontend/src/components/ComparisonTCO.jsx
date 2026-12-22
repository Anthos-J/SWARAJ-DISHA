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
import { AlertTriangle, Briefcase, Download, Plus, ShieldAlert, Trash2, Users } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import {
  COMMITMENT_LABELS,
  formatInrCr,
  formatInterconnect,
  formatMw,
  formatRate,
  formatUsd,
  getBucketMeta,
} from '../utils/formatters';
import BlindRFQDealRoom from './BlindRFQDealRoom';

const HOURS_PER_MONTH = 730;
const COMMITMENT_PRIORITY = [
  'reserved_3yr_plus',
  'reserved_2yr',
  'reserved_1yr',
  'reserved_short',
  'reserved_unspecified',
  'on_demand',
];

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
    showToast,
    theme,
  } = useAtlas();
  const isDark = theme === 'dark';

  const [deskMode, setDeskMode] = useState('client'); // 'client' | 'brokerage'
  const [dossiers, setDossiers] = useState([]);
  const [chips, setChips] = useState([]);
  const [loading, setLoading] = useState(false);

  const [gpuLabel, setGpuLabel] = useState(activeMatch?.sizing?.selected_gpu || 'B300');
  const [gpuCount, setGpuCount] = useState(Math.min(512, Math.max(8, activeMatch?.sizing?.gpu_count || 64)));
  const [contractMonths, setContractMonths] = useState(36);
  const [storageNetPct, setStorageNetPct] = useState(12);
  const [aiopsPct, setAiopsPct] = useState(8);
  const [exporting, setExporting] = useState(false);

  // Module 2A: ESDS Brokerage Margin & SWARAJ Attach Simulator state
  const [wholesaleRate, setWholesaleRate] = useState('4.10');
  const [fxRate, setFxRate] = useState('85');
  const [spreadPct, setSpreadPct] = useState(6);
  const [swarajCloud, setSwarajCloud] = useState(true);
  const [swarajBodhi, setSwarajBodhi] = useState(true);
  const [managedSec, setManagedSec] = useState(true);
  const [fxHedge, setFxHedge] = useState(true);
  const [wholesaleSourceLabel, setWholesaleSourceLabel] = useState('Manual / Reference Rate');
  const [brokerageResult, setBrokerageResult] = useState(null);
  const [simulating, setSimulating] = useState(false);

  // Consume 1-click "Load into Brokerage Desk" seed from BlindRFQDealRoom
  useEffect(() => {
    if (brokerageSeedRate?.rate) {
      setWholesaleRate(String(Number(brokerageSeedRate.rate).toFixed(2)));
      setWholesaleSourceLabel(
        `RFQ Quote — ${brokerageSeedRate.providerName || 'Partner'}`
      );
      setDeskMode('brokerage');
      setBrokerageSeedRate(null);
    }
  }, [brokerageSeedRate, setBrokerageSeedRate]);

  // Sync defaults when user runs a new match
  useEffect(() => {
    if (activeMatch?.sizing) {
      setGpuLabel(activeMatch.sizing.selected_gpu || 'B300');
      setGpuCount(Math.min(512, Math.max(8, activeMatch.sizing.gpu_count || 64)));
    }
  }, [activeMatch]);

  useEffect(() => {
    api.getChips().then((res) => setChips(res.chips || [])).catch(() => {});
  }, []);

  useEffect(() => {
    const ids = shortlistIds.length > 0 ? shortlistIds : [];
    if (!ids.length) {
      setDossiers([]);
      return;
    }
    setLoading(true);
    Promise.all(ids.map((id) => api.getFacility(id).catch(() => null)))
      .then((res) => setDossiers(res.filter(Boolean)))
      .finally(() => setLoading(false));
  }, [shortlistIds]);

  const chipPhysics = useMemo(() => {
    const alias = { GB200: 'B200', GB300: 'B300', GH200: 'H200', 'H100 PCIe / NVL': 'H100', 'A100 40GB': 'A100' };
    const key = alias[gpuLabel] || gpuLabel;
    return (
      chips.find((c) => c.amcompute_gpu_label === gpuLabel) ||
      chips.find((c) => c.chip_name === key) ||
      chips.find((c) => c.chip_name === 'B300') ||
      { tdp_watts: 1400, approx_chip_cost_usd: 43000 }
    );
  }, [chips, gpuLabel]);

  const clusterMw = ((gpuCount * (chipPhysics.tdp_watts || 1400) * 1.45) / 1_000_000);
  const overheadMult = 1 + (storageNetPct + aiopsPct) / 100;
  const totalHours = contractMonths * HOURS_PER_MONTH;
  const turnkeyCapex = gpuCount * (chipPhysics.approx_chip_cost_usd || 43000) * 1.6;
  const turnkeyOpex = clusterMw * 1000 * 150 * contractMonths;
  const turnkeyTotal = turnkeyCapex + turnkeyOpex;

  const computedRows = useMemo(() => {
    const skuOrder =
      gpuLabel === 'GB200' ? ['GB200', 'B200'] : gpuLabel === 'GB300' ? ['GB300', 'B300'] : [gpuLabel];
    return dossiers.map((d) => {
      const fac = d.facility;
      const clean = d.clean_offerings || [];
      let chosen = null;
      let onDemand = null;
      for (const sku of skuOrder) {
        const pool = clean.filter((o) => o.gpu_label === sku && o.usd_per_gpu_hour != null);
        if (!pool.length) continue;
        const odPool = pool.filter((o) => o.commitment_tier === 'on_demand');
        if (odPool.length) onDemand = Math.min(...odPool.map((o) => Number(o.usd_per_gpu_hour)));
        for (const tier of COMMITMENT_PRIORITY) {
          const tierPool = pool.filter((o) => o.commitment_tier === tier);
          if (tierPool.length) {
            chosen = tierPool.reduce((a, b) => (Number(a.usd_per_gpu_hour) < Number(b.usd_per_gpu_hour) ? a : b));
            break;
          }
        }
        if (chosen) break;
      }

      const hourly = chosen ? Number(chosen.usd_per_gpu_hour) : null;
      const reservedTotalM = hourly != null ? Number(((gpuCount * hourly * totalHours * overheadMult) / 1_000_000).toFixed(2)) : 0;
      const odTotalM = onDemand != null ? Number(((gpuCount * onDemand * totalHours * overheadMult) / 1_000_000).toFixed(2)) : 0;
      const matchObj = activeMatch?.matches?.find((m) => m.facility_id === fac.facility_id);
      const isDelayRisk = fac.energized_mw === 0 || String(fac.status || '').toLowerCase().includes('under construction');
      const delayMonthly = isDelayRisk ? gpuCount * (hourly ?? 4.0) * HOURS_PER_MONTH * 0.35 : 0;

      return {
        facility: fac,
        chosen,
        hourly,
        onDemand,
        reservedTotalM,
        odTotalM,
        turnkeyTotalM: Number((turnkeyTotal / 1_000_000).toFixed(2)),
        matchObj,
        isDelayRisk,
        delayMonthly,
      };
    });
  }, [dossiers, gpuLabel, gpuCount, totalHours, overheadMult, turnkeyTotal, activeMatch]);

  const chartData = computedRows.map((r) => ({
    name: r.facility.provider_name.replace('Software Solution', '').trim().slice(0, 18),
    onDemandM: r.odTotalM || null,
    reservedM: r.reservedTotalM || null,
    turnkeyM: r.turnkeyTotalM,
  }));

  const delayCount = computedRows.filter((r) => r.isDelayRisk).length;

  const currentBrokerageScenario = useMemo(() => {
    const wh = Number(wholesaleRate);
    const fx = Number(fxRate);
    if (!Number.isFinite(wh) || wh <= 0 || !Number.isFinite(fx) || fx <= 0) return null;
    return {
      gpu_label: gpuLabel,
      gpu_count: gpuCount,
      contract_months: contractMonths,
      wholesale_usd_hr: wh,
      fx_usd_to_inr: fx,
      wholesale_spread_pct: spreadPct,
      include_swaraj_portable_cloud: swarajCloud,
      swaraj_portable_cloud_pct: 8.0,
      include_swaraj_bodhi_aiops: swarajBodhi,
      swaraj_bodhi_aiops_pct: 5.0,
      include_managed_security: managedSec,
      managed_security_pct: 4.0,
      include_fx_hedge_buffer: fxHedge,
      fx_hedge_buffer_pct: 3.0,
    };
  }, [gpuLabel, gpuCount, contractMonths, wholesaleRate, fxRate, spreadPct, swarajCloud, swarajBodhi, managedSec, fxHedge]);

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

  const handleLoadFromShortlist = (row) => {
    if (row.hourly != null) {
      setWholesaleRate(Number(row.hourly).toFixed(2));
      setWholesaleSourceLabel(`Clean Price — ${row.facility.provider_name}`);
    }
  };

  const handleExport = async () => {
    if (!shortlistIds.length) return;
    setExporting(true);
    try {
      const includeBrokerage = deskMode === 'brokerage' && currentBrokerageScenario != null;
      await api.exportBOQ({
        brief_id: activeMatch?.brief_id || null,
        facility_ids: shortlistIds,
        gpu_label: gpuLabel,
        gpu_count: gpuCount,
        contract_months: contractMonths,
        timeline_weeks: 13,
        storage_network_uplift_pct: storageNetPct,
        managed_aiops_pct: aiopsPct,
        client_name: activeMatch?.client_name || 'Confidential Enterprise Client',
        is_confidential: activeMatch?.is_confidential ?? true,
        compliance_required: ['RBI', 'MeitY', 'India_Data_Residency'],
        anonymized_code: includeBrokerage ? 'ESDS-INTERNAL-BOQ-MARGIN' : 'ESDS-BOQ-EXPORT',
        brokerage_scenario: includeBrokerage ? currentBrokerageScenario : null,
        brokerage_items: includeBrokerage
          ? computedRows.map((r) => ({
              provider_name: r.facility.provider_name,
              site_name: r.facility.site_name,
              wholesale_usd_hr: r.hourly,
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
      setExporting(false);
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
            disabled={!shortlistIds.length || exporting}
            onClick={handleExport}
            className="flex items-center gap-1.5 rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:opacity-90 disabled:opacity-50 shadow-glow"
          >
            <Download className="h-3.5 w-3.5" />
            <span>
              {exporting
                ? 'Generating .xlsx...'
                : deskMode === 'brokerage'
                ? 'Export Internal BoQ + Margin (.xlsx)'
                : 'Export Commercial BoQ (.xlsx)'}
            </span>
          </button>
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
              Source: <strong className="text-ivory">{wholesaleSourceLabel}</strong> · Exact engine math synced to Excel Sheet 4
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
                    value={wholesaleRate}
                    onChange={(e) => {
                      setWholesaleRate(e.target.value);
                      setWholesaleSourceLabel('Manual Edit');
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
                    value={fxRate}
                    onChange={(e) => setFxRate(e.target.value)}
                    className="h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  />
                </label>
              </div>
              <SliderBox
                label="Wholesale Spread (% of Cost)"
                value={`+${spreadPct}%`}
                min={0}
                max={20}
                step={0.5}
                raw={spreadPct}
                onChange={setSpreadPct}
              />
              {computedRows.some((r) => r.hourly != null) && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[10px] text-muted">Prefill from shortlist:</span>
                  {computedRows
                    .filter((r) => r.hourly != null)
                    .map((r) => (
                      <button
                        key={r.facility.facility_id}
                        onClick={() => handleLoadFromShortlist(r)}
                        className="rounded border border-hairline bg-obsidian px-2 py-0.5 font-mono text-[10px] text-ivory hover:border-champagne/60"
                      >
                        {r.facility.provider_name.split(' ')[0]} ${Number(r.hourly).toFixed(2)}
                      </button>
                    ))}
                </div>
              )}
            </div>

            <div className="lg:col-span-4 grid grid-cols-1 gap-2 sm:grid-cols-2">
              <AttachToggle
                checked={swarajCloud}
                onChange={setSwarajCloud}
                title="SWARAJ Portable Cloud"
                pct="+8%"
                desc="Multi-cloud orchestration"
              />
              <AttachToggle
                checked={swarajBodhi}
                onChange={setSwarajBodhi}
                title="SWARAJ Bodhi AIOps"
                pct="+5%"
                desc="Observability & GPU healing"
              />
              <AttachToggle
                checked={managedSec}
                onChange={setManagedSec}
                title="24×7 Managed Security"
                pct="+4%"
                desc="Hansa SIEM · Nandi PAM · Garuda"
              />
              <AttachToggle
                checked={fxHedge}
                onChange={setFxHedge}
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
                    <Legend wrapperStyle={{ fontSize: '10px' }} />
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
            {['B300', 'GB300', 'B200', 'GB200', 'H200', 'H100 SXM', 'MI355X', 'MI350X', 'MI300X'].map((g) => (
              <option key={g} value={g}>{g}</option>
            ))}
          </select>
        </div>
        <SliderBox label="GPU Count" value={`${gpuCount} GPUs`} min={8} max={512} step={8} raw={gpuCount} onChange={setGpuCount} />
        <SliderBox label="Contract Term" value={`${contractMonths} mo`} min={12} max={36} step={6} raw={contractMonths} onChange={setContractMonths} />
        <SliderBox label="Storage / Net Uplift" value={`+${storageNetPct}%`} min={0} max={30} step={2} raw={storageNetPct} onChange={setStorageNetPct} />
        <SliderBox label="ESDS Managed AIOps" value={`+${aiopsPct}%`} min={0} max={25} step={1} raw={aiopsPct} onChange={setAiopsPct} />
      </div>

      {/* Power & Turnkey Summary Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-elevated/70 px-4 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-5">
          <span>
            Envelope: <strong className="font-mono text-emerald-400">{clusterMw.toFixed(3)} MW</strong>
          </span>
          <span>
            Turnkey CapEx: <strong className="font-mono text-champagne">{formatUsd(turnkeyCapex)}</strong>
          </span>
          <span>
            {contractMonths}-Mo Colo OpEx: <strong className="font-mono text-ivory">{formatUsd(turnkeyOpex)}</strong>
          </span>
          <span>
            Total Build-to-Own: <strong className="font-mono text-ivory">{formatUsd(turnkeyTotal)}</strong>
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
      ) : loading ? (
        <div className="py-12 text-center text-xs text-muted">Loading shortlisted facility dossiers...</div>
      ) : (
        <>
          {/* Comparison Matrix */}
          <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
            <table className="w-full min-w-[900px] text-left text-xs">
              <thead className="border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
                <tr>
                  <th className="px-3 py-2.5">Site / Provider</th>
                  <th className="px-3 py-2.5">Bucket</th>
                  <th className="px-3 py-2.5">Energized / Peak MW</th>
                  <th className="px-3 py-2.5">Fit Score</th>
                  <th className="px-3 py-2.5">Clean Rate ({gpuLabel})</th>
                  <th className="px-3 py-2.5">Interconnect</th>
                  <th className="px-3 py-2.5">{contractMonths}-Mo Rental</th>
                  <th className="px-3 py-2.5">Monthly Delay Cost</th>
                  <th className="px-3 py-2.5"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline/70">
                {computedRows.map((row) => {
                  const bm = getBucketMeta(row.facility.supply_bucket);
                  return (
                    <tr key={row.facility.facility_id} className="hover:bg-elevated/40">
                      <td className="px-3 py-2.5">
                        <div className="font-semibold text-ivory">{row.facility.site_name}</div>
                        <div className="text-[10px] text-muted">
                          {row.facility.provider_name} · {row.facility.country} · <span className="font-mono">{row.facility.coord_precision}</span>
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={`rounded border px-2 py-0.5 text-[10px] font-medium ${bm.bgClass}`}>
                          {bm.short}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        <span className={row.facility.energized_mw === 0 ? 'text-amber-400' : 'text-emerald-400'}>
                          {formatMw(row.facility.energized_mw)}
                        </span>
                        <span className="text-muted"> / {formatMw(row.facility.peak_planned_mw)}</span>
                      </td>
                      <td className="px-3 py-2.5 font-mono font-bold text-champagne tabular-nums">
                        {row.matchObj ? row.matchObj.fit_score.toFixed(1) : '—'}
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        {row.hourly != null ? (
                          <div>
                            <div className="font-semibold text-champagne">{formatRate(row.hourly)}</div>
                            <div className="text-[10px] text-muted">
                              {COMMITMENT_LABELS[row.chosen?.commitment_tier] || row.chosen?.commitment_tier}
                            </div>
                          </div>
                        ) : (
                          <span className="text-muted">Enterprise Quote</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-muted">
                        {formatInterconnect(row.chosen?.interconnect)}
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                        {row.reservedTotalM > 0 ? `$${row.reservedTotalM.toFixed(2)}M` : 'Enterprise Quote'}
                      </td>
                      <td className="px-3 py-2.5 font-mono tabular-nums">
                        {row.isDelayRisk ? (
                          <span className="text-amber-400">{formatUsd(row.delayMonthly)}/mo</span>
                        ) : (
                          <span className="text-emerald-400">Ready</span>
                        )}
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <button
                          onClick={() => toggleShortlist(row.facility.facility_id)}
                          className="rounded border border-hairline p-1.5 text-muted hover:text-red-400"
                          title="Remove from shortlist"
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
                  Only verified clean offerings plotted for rental bars; unpriced providers require Blind RFQ quote.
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
                  <Legend wrapperStyle={{ fontSize: '11px', color: isDark ? '#A8A29E' : '#475569' }} />
                  <Bar dataKey="onDemandM" name="On-Demand Rental ($M)" fill="#EA580C" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="reservedM" name="Best Reserved Rental ($M)" fill={isDark ? '#10B981' : '#059669'} radius={[4, 4, 0, 0]} />
                  <Bar dataKey="turnkeyM" name="Turnkey Build CapEx+OpEx ($M)" fill={isDark ? '#D6B472' : '#B48A3E'} radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </>
      )}

      {/* Blind RFQ Deal Room */}
      <BlindRFQDealRoom
        shortlistIds={shortlistIds}
        gpuLabel={gpuLabel}
        gpuCount={gpuCount}
        contractMonths={contractMonths}
        timelineWeeks={13}
        complianceRequired={['RBI', 'MeitY', 'India_Data_Residency']}
      />
    </div>
  );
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
