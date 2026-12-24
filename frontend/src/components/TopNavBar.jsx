import React from 'react';
import {
  Activity,
  BadgeCheck,
  Database,
  FileText,
  Globe2,
  HeartPulse,
  IndianRupee,
  LogOut,
  Moon,
  Scale,
  Sparkles,
  Sun,
  Zap,
} from 'lucide-react';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';

const NAV_ITEMS = [
  { id: 'map', label: 'War Room', icon: Globe2 },
  { id: 'compare', label: 'TCO & Deal Room', icon: Scale },
  { id: 'rates', label: 'Rate Card', icon: IndianRupee },
  { id: 'sales', label: 'Sales & Billing', icon: FileText },
  { id: 'directory', label: 'Pricing Directory', icon: Database },
  { id: 'radar', label: 'Demand Radar', icon: Activity },
  { id: 'health', label: 'GPU Health', icon: HeartPulse },
  { id: 'partners', label: 'Partner Ops', icon: BadgeCheck },
];

export default function TopNavBar() {
  const {
    activeView,
    setActiveView,
    mapData,
    shortlistIds,
    pendingSubmissionsCount,
    setBriefModalOpen,
    activeMatch,
    setMatchRailOpen,
    theme,
    toggleTheme,
  } = useAtlas();

  const { user, isDemo, isOps, signOut } = useAuth();

  const kpis = mapData?.meta?.kpis;
  const liveGw = kpis ? (kpis.tracked_live_mw / 1000).toFixed(2) : '—';

  return (
    <header className="relative z-30 flex h-14 shrink-0 items-center justify-between gap-2 border-b border-hairline bg-panel/95 px-3 backdrop-blur-md">
      {/* Brand */}
      <div className="flex min-w-0 items-center gap-2.5">
        <button
          onClick={() => setActiveView('map')}
          className="hidden shrink-0 items-center gap-2 text-left group sm:flex"
        >
          <div className="flex h-8 w-8 items-center justify-center rounded-md border border-champagne/40 bg-champagne/10 shadow-glow">
            <Zap className="h-4 w-4 text-champagne" />
          </div>
          {/* The match button needs this space, or it covers the last tab */}
          <div className={`hidden leading-tight whitespace-nowrap md:block ${activeMatch ? 'xl:max-[1399px]:hidden' : ''}`}>
            <div className="font-display text-[13px] font-semibold tracking-tight text-ivory group-hover:text-champagne transition-colors">
              SWARAJ DISHA
            </div>
            <div className="text-[10px] text-muted">
              Global AI Factory Atlas · ESDS
            </div>
          </div>
        </button>

        <div className="hidden h-6 w-px bg-hairline lg:block" />

        {/* View Switcher */}
        <nav aria-label="Views" className="flex min-w-0 items-center gap-0.5 overflow-x-auto rounded-lg border border-hairline bg-obsidian p-0.5 [scrollbar-width:none] sm:shrink-0 sm:overflow-visible">
          {NAV_ITEMS.filter((item) => item.id !== 'partners' || isOps).map(({ id, label, icon: Icon }) => {
            const active = activeView === id;
            return (
              <button
                key={id}
                onClick={() => setActiveView(id)}
                aria-label={label}
                title={label}
                aria-current={active ? 'page' : undefined}
                className={`flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-1.5 py-1.5 text-[11px] sm:px-2 font-medium transition-all ${
                  active
                    ? 'bg-panel text-champagne shadow-[inset_0_0_0_1px_rgba(180,138,62,0.4)]'
                    : 'text-muted hover:text-ivory hover:bg-elevated/60'
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">{label}</span>
                {id === 'compare' && shortlistIds.length > 0 && (
                  <span className="ml-0.5 rounded bg-champagne/20 px-1 py-0.2 font-mono text-[10px] font-semibold text-champagne tabular-nums">
                    {shortlistIds.length}
                  </span>
                )}
                {id === 'partners' && pendingSubmissionsCount > 0 && (
                  <span
                    title={`${pendingSubmissionsCount} partner submission(s) pending ESDS review`}
                    className="ml-0.5 rounded bg-amber-100 px-1 py-0.2 font-mono text-[10px] font-semibold text-amber-800 dark:bg-amber-500/20 dark:text-amber-300 tabular-nums"
                  >
                    {pendingSubmissionsCount}
                  </span>
                )}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Live KPI Pills + CTA */}
      <div className="flex shrink-0 items-center gap-1">
        <div className={`hidden items-center gap-1 ${activeMatch || !isDemo ? 'min-[1700px]:flex' : 'min-[1400px]:flex'}`}>
          <KpiPill label="Sites" value={kpis?.matchable_sites ?? '—'} />
          <KpiPill label="ESDS" value={kpis?.esds_native_sites ?? '—'} accent="emerald" />
          <KpiPill
            label="MW"
            value={kpis ? `${liveGw} GW` : '—'}
            title={`Sum of disclosed energized_mw across ${kpis?.disclosed_mw_count ?? 0} matchable sites (undisclosed Tier III sites excluded, not treated as 0).`}
          />
          <KpiPill
            label="Prices"
            value={kpis?.clean_offerings_total?.toLocaleString() ?? '—'}
            title={`Strictly excludes ${kpis?.outlier_offerings_total ?? 'all'} flagged outlier rows.`}
          />
        </div>

        {activeMatch && (
          <button
            onClick={() => {
              setActiveView('map');
              setMatchRailOpen(true);
            }}
            className="hidden xl:flex items-center gap-1.5 whitespace-nowrap rounded-md border border-emerald-300 bg-emerald-50 px-2 py-1.5 text-[11px] font-medium text-emerald-800 hover:bg-emerald-100 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-300 dark:hover:bg-emerald-500/20 transition-colors"
          >
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-600 dark:bg-emerald-400 animate-pulse" />
            {activeMatch.sizing.gpu_count}× {activeMatch.sizing.selected_gpu}
          </button>
        )}

        <button
          onClick={toggleTheme}
          title={`Switch to ${theme === 'light' ? 'Dark' : 'Light'} mode`}
          aria-label="Toggle light and dark theme"
          className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-hairline bg-obsidian text-muted hover:border-champagne hover:text-ivory transition-colors"
        >
          {theme === 'light' ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4 text-champagne" />}
        </button>

        <button
          onClick={() => setBriefModalOpen(true)}
          className="flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md bg-ctaBg px-2.5 py-1.5 text-[11px] font-semibold text-ctaFg hover:bg-ctaHover transition-colors shadow-glow"
        >
          <Sparkles className="h-3.5 w-3.5" />
          <span className="sr-only sm:not-sr-only">New Brief</span>
        </button>

        {!isDemo && (
          <button
            onClick={signOut}
            title={`Sign out ${user.name}`}
            aria-label={`Sign out ${user.name}`}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-hairline bg-obsidian text-muted hover:border-champagne hover:text-ivory transition-colors"
          >
            <LogOut className="h-4 w-4" />
          </button>
        )}
      </div>
    </header>
  );
}

function KpiPill({ label, value, accent = 'default', title }) {
  return (
    <div
      title={title}
      className="flex items-center gap-1 whitespace-nowrap rounded border border-hairline bg-obsidian px-1.5 py-1"
    >
      <span className="text-[9px] uppercase tracking-wider text-muted">{label}</span>
      <span
        className={`font-mono text-[11px] font-semibold tabular-nums ${
          accent === 'emerald' ? 'text-emerald-700 dark:text-emerald-400' : 'text-ivory'
        }`}
      >
        {value}
      </span>
    </div>
  );
}
