import React, { useState } from 'react';
import {
  ChevronLeft,
  ChevronRight,
  Eye,
  MapPin,
  Radio,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Zap,
} from 'lucide-react';
import { useAtlas } from '../state/AtlasContext';
import { BUCKET_META } from '../utils/formatters';
import { LATENCY_HUBS, LATENCY_RINGS } from '../utils/geo';

const MATCHABLE_BUCKETS = [
  'esds_native',
  'sovereign_ai_factory',
  'neocloud',
  'hyperscaler',
  'turnkey_oem',
  'colocation_shell',
];

export default function MapFilterBar() {
  const {
    filters,
    setFilters,
    toggleBucket,
    resetFilters,
    mapData,
    navIndex,
    navigateSite,
    showCityLabels,
    setShowCityLabels,
    latencyHub,
    selectLatencyHub,
    activeMatch,
    matchRailOpen,
    theme,
  } = useAtlas();
  const [intelOpen, setIntelOpen] = useState(false);

  const meta = mapData?.meta;
  const count = mapData?.features?.length ?? 0;
  const intelActiveCount =
    (filters.show_captive ? 1 : 0) +
    (filters.show_depin ? 1 : 0) +
    (filters.show_consumer ? 1 : 0);
  const railOffsetClass = activeMatch && matchRailOpen ? 'left-[412px]' : 'left-3';

  return (
    <div className={`pointer-events-none absolute ${railOffsetClass} right-3 top-3 z-20 flex flex-col items-start gap-2 transition-all`}>
      {/* Row 1: Filter Ribbon */}
      <div className="pointer-events-auto flex flex-wrap items-center gap-1.5 rounded-xl border border-hairline bg-panel/95 p-2 shadow-panel backdrop-blur-md">
        {/* Search */}
        <div className="relative flex items-center">
          <Search className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted" />
          <input
            type="text"
            value={filters.search}
            onChange={(e) => setFilters((p) => ({ ...p, search: e.target.value }))}
            placeholder="Site, city, GPU..."
            aria-label="Search sites"
            maxLength={200}
            className="h-8 w-36 rounded-lg border border-hairline bg-obsidian pl-8 pr-2.5 text-xs text-ivory placeholder:text-muted focus:border-champagne focus:outline-none"
          />
        </div>

        {/* Supply Bucket Pills */}
        <div className="flex flex-wrap items-center gap-1">
          {MATCHABLE_BUCKETS.map((b) => {
            const bm = BUCKET_META[b];
            const active = filters.buckets.includes(b);
            return (
              <button
                key={b}
                onClick={() => toggleBucket(b)}
                aria-pressed={active}
                className={`flex items-center gap-1.5 rounded-full border px-2 py-1 text-[11px] font-medium transition-all ${
                  active
                    ? bm.bgClass
                    : 'border-hairline bg-obsidian text-muted hover:border-ivory/30 hover:text-ivory'
                }`}
              >
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: theme === 'dark' ? bm.darkColor : bm.color }}
                />
                <span>{bm.short}</span>
              </button>
            );
          })}
        </div>

        <div className="hidden h-5 w-px bg-hairline md:block" />

        {/* Country Dropdown */}
        <select
          value={filters.country}
          onChange={(e) => setFilters((p) => ({ ...p, country: e.target.value }))}
          aria-label="Filter by country"
          className="h-8 w-36 rounded-lg border border-hairline bg-obsidian px-2 text-xs text-ivory focus:border-champagne focus:outline-none"
        >
          <option value="">All Countries (45)</option>
          {(meta?.countries || []).map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>

        {/* GPU Dropdown */}
        <select
          value={filters.gpu}
          onChange={(e) => setFilters((p) => ({ ...p, gpu: e.target.value }))}
          aria-label="Filter by GPU SKU"
          className="h-8 w-28 rounded-lg border border-hairline bg-obsidian px-2 text-xs text-ivory focus:border-champagne focus:outline-none"
        >
          <option value="">All GPUs</option>
          {(meta?.gpus || []).map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </select>

        {/* Energized MW > 0 Toggle */}
        <button
          onClick={() => setFilters((p) => ({ ...p, energized_only: !p.energized_only }))}
          title="Only sites with disclosed live power above 0 MW"
          aria-pressed={filters.energized_only}
          className={`flex h-8 items-center gap-1 rounded-lg border px-2.5 text-[11px] font-medium transition-colors ${
            filters.energized_only
              ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/50 dark:bg-emerald-500/15 dark:text-emerald-300'
              : 'border-hairline bg-obsidian text-muted hover:text-ivory'
          }`}
        >
          <Zap className="h-3 w-3" />
          <span>Energized</span>
        </button>

        {/* Intel Layers Popover */}
        <div
          className="relative"
          onKeyDown={(e) => {
            if (e.key !== 'Escape' || !intelOpen) return;
            e.stopPropagation(); // the first Escape closes only this menu
            setIntelOpen(false);
          }}
        >
          <button
            onClick={() => setIntelOpen((v) => !v)}
            aria-expanded={intelOpen}
            className={`flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[11px] font-medium transition-colors ${
              intelActiveCount > 0
                ? 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/50 dark:bg-amber-500/15 dark:text-amber-300'
                : 'border-hairline bg-obsidian text-muted hover:text-ivory'
            }`}
          >
            <Eye className="h-3.5 w-3.5" />
            <span>Intel Layers</span>
            {intelActiveCount > 0 && (
              <span className="rounded bg-amber-200 px-1 font-mono text-[10px] font-semibold text-amber-900 dark:bg-amber-500/30 dark:text-amber-200">
                {intelActiveCount}
              </span>
            )}
          </button>

          {intelOpen && (
            <div className="absolute right-0 top-10 w-64 rounded-xl border border-hairline bg-panel p-3 shadow-panel">
              <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
                <SlidersHorizontal className="h-3 w-3 text-champagne" />
                Non-Matchable Intel Toggles
              </div>
              <p className="mb-2.5 text-[11px] leading-snug text-muted">
                Hidden by default. <strong className="text-ivory">Captive Intel</strong> is never recommended in client matches.
              </p>
              <label className="flex cursor-pointer items-center justify-between py-1.5 text-xs text-ivory hover:text-champagne">
                <span>Captive Hyperscale / Labs (30)</span>
                <input
                  type="checkbox"
                  checked={filters.show_captive}
                  onChange={(e) => setFilters((p) => ({ ...p, show_captive: e.target.checked }))}
                  className="accent-champagne"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between py-1.5 text-xs text-ivory hover:text-champagne">
                <span>DePIN Marketplaces (1)</span>
                <input
                  type="checkbox"
                  checked={filters.show_depin}
                  onChange={(e) => setFilters((p) => ({ ...p, show_depin: e.target.checked }))}
                  className="accent-champagne"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between py-1.5 text-xs text-ivory hover:text-champagne">
                <span>Consumer GPU Clouds (6)</span>
                <input
                  type="checkbox"
                  checked={filters.show_consumer}
                  onChange={(e) => setFilters((p) => ({ ...p, show_consumer: e.target.checked }))}
                  className="accent-champagne"
                />
              </label>
            </div>
          )}
        </div>

        {/* Reset */}
        <button
          onClick={resetFilters}
          title="Reset all filters"
          aria-label="Reset all filters"
          className="flex h-8 w-8 items-center justify-center rounded-lg border border-hairline bg-obsidian text-muted hover:text-ivory"
        >
          <RotateCcw className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Row 2: City Labels toggle, latency hub, and < Prev 1 / 165 Next > */}
      <div className="pointer-events-auto flex flex-wrap items-center gap-2">
        <button
          onClick={() => setShowCityLabels((v) => !v)}
          title="Toggle major city labels below zoom 6"
          className={`flex h-9 items-center gap-1.5 rounded-xl border px-3 text-[11px] font-medium shadow-panel backdrop-blur-md transition-colors ${
            showCityLabels
              ? 'border-champagne bg-champagne/15 text-ivory'
              : 'border-hairline bg-panel/95 text-muted hover:text-ivory'
          }`}
        >
          <MapPin className={`h-3.5 w-3.5 ${showCityLabels ? 'text-champagne' : 'text-muted'}`} />
          <span>City Labels: {showCityLabels ? 'On' : 'Off'}</span>
        </button>

        <label
          title="Estimated fibre round-trip time, not measured"
          className={`flex h-9 items-center gap-1.5 rounded-xl border pl-3 pr-1.5 text-[11px] font-medium shadow-panel backdrop-blur-md ${
            latencyHub ? 'border-champagne bg-panel text-ivory' : 'border-hairline bg-panel/95 text-muted'
          }`}
        >
          <Radio className={`h-3.5 w-3.5 ${latencyHub ? 'text-champagne' : 'text-muted'}`} />
          <span>Latency from:</span>
          <select
            value={latencyHub?.id || ''}
            onChange={(e) => selectLatencyHub(e.target.value)}
            className="h-6 rounded-md border border-hairline bg-obsidian px-1 text-[11px] text-ivory focus:border-champagne focus:outline-none"
          >
            <option value="">Off</option>
            {LATENCY_HUBS.map((h) => (
              <option key={h.id} value={h.id}>
                {h.name}
              </option>
            ))}
          </select>
        </label>

        <div className="flex h-9 items-center gap-1 rounded-xl border border-hairline bg-panel/95 px-2 shadow-panel backdrop-blur-md">
          <button
            onClick={() => navigateSite(-1)}
            title="Previous site (← Arrow)"
            aria-label="Previous site"
            className="flex h-6 items-center gap-1 rounded-md border border-hairline bg-obsidian px-2 text-[11px] font-medium text-ivory hover:border-champagne hover:text-champagne"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Prev</span>
          </button>
          <div className="min-w-[66px] text-center font-mono text-[11px] font-medium text-ivory tabular-nums">
            {count > 0 ? `${navIndex + 1} / ${count}` : '0 / 0'}
          </div>
          <button
            onClick={() => navigateSite(1)}
            title="Next site (→ Arrow)"
            aria-label="Next site"
            className="flex h-6 items-center gap-1 rounded-md border border-hairline bg-obsidian px-2 text-[11px] font-medium text-ivory hover:border-champagne hover:text-champagne"
          >
            <span className="hidden sm:inline">Next</span>
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Row 3: ring key, only while latency is on */}
      {latencyHub && (
        <div className="pointer-events-auto flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-hairline bg-panel/95 px-3 py-1.5 text-[11px] text-ivory shadow-panel backdrop-blur-md">
          {LATENCY_RINGS.map(({ ms, dash }) => (
            <span key={ms} className="flex items-center gap-1.5">
              <svg width="22" height="4" aria-hidden="true">
                <line
                  x1="0"
                  y1="2"
                  x2="22"
                  y2="2"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeDasharray={dash?.join(' ')}
                />
              </svg>
              &lt;{ms} ms
            </span>
          ))}
          <span className="text-muted">Estimated fibre RTT, not measured</span>
        </div>
      )}
    </div>
  );
}
