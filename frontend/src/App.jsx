import React, { Component, useEffect } from 'react';
import { ArrowRight, Scale, Trash2 } from 'lucide-react';
import { AtlasProvider, useAtlas } from './state/AtlasContext';
import TopNavBar from './components/TopNavBar';
import MapFilterBar from './components/MapFilterBar';
import WarRoomMap from './components/WarRoomMap';
import FacilityDossier from './components/FacilityDossier';
import BriefIntakeModal from './components/BriefIntakeModal';
import MatchResultsRail from './components/MatchResultsRail';
import ComparisonTCO from './components/ComparisonTCO';
import PricingDirectory from './components/PricingDirectory';
import DemandRadar from './components/DemandRadar';
import AttributionFooter from './components/AttributionFooter';
import VendorQuotePage from './components/VendorQuotePage';
import PartnerClaimPage from './components/PartnerClaimPage';
import PartnerAdminQueue from './components/PartnerAdminQueue';

class MapErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, message: error?.message || 'Unexpected map rendering error' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-full w-full items-center justify-center bg-[#0B0A09] p-6 text-center">
          <div className="max-w-md rounded-2xl border border-amber-500/40 bg-panel p-6 space-y-3">
            <h2 className="font-display text-base font-semibold text-ivory">
              Map Engine Recovery
            </h2>
            <p className="text-xs text-muted">{this.state.message}</p>
            <button
              onClick={() => window.location.reload()}
              className="rounded-lg bg-champagne px-4 py-2 text-xs font-semibold text-obsidian"
            >
              Reload War Room
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

function AtlasShell() {
  const {
    activeView,
    setActiveView,
    shortlistIds,
    setShortlistIds,
    activeMatch,
    matchRailOpen,
    briefModalOpen,
    toast,
    navigateSite,
  } = useAtlas();

  // Global Left/Right Arrow keyboard site traversal when viewing War Room map
  useEffect(() => {
    const onKeyDown = (e) => {
      if (activeView !== 'map' || briefModalOpen) return;
      const tag = e.target?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.target?.isContentEditable) return;
      if (e.key === 'ArrowRight') {
        e.preventDefault();
        navigateSite(1);
      } else if (e.key === 'ArrowLeft') {
        e.preventDefault();
        navigateSite(-1);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [activeView, briefModalOpen, navigateSite]);

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-obsidian text-ivory">
      <TopNavBar />

      <main className="relative flex-1 overflow-hidden">
        {activeView === 'map' && (
          <div className="relative h-full w-full">
            <MapErrorBoundary>
              <WarRoomMap />
            </MapErrorBoundary>
            <MapFilterBar />
            <MatchResultsRail />
            <FacilityDossier />

            {/* Floating Shortlist Comparison Tray */}
            {shortlistIds.length > 0 && (
              <div
                className={`pointer-events-auto absolute bottom-4 z-20 flex -translate-x-1/2 items-center gap-3 rounded-full border border-champagne/50 bg-panel/95 px-4 py-2 shadow-glow backdrop-blur-md transition-all ${
                  activeMatch && matchRailOpen ? 'left-[calc(50%+200px)]' : 'left-1/2'
                }`}
              >
                <span className="flex items-center gap-1.5 text-xs font-medium text-ivory">
                  <Scale className="h-3.5 w-3.5 text-champagne" />
                  <span className="font-mono text-champagne">{shortlistIds.length}/5</span> shortlisted
                </span>
                <button
                  onClick={() => setActiveView('compare')}
                  className="flex items-center gap-1 rounded-full bg-ctaBg px-3 py-1 text-xs font-semibold text-ctaFg hover:opacity-90"
                >
                  <span>Compare &amp; TCO</span>
                  <ArrowRight className="h-3 w-3" />
                </button>
                <button
                  onClick={() => setShortlistIds([])}
                  title="Clear shortlist"
                  className="text-muted hover:text-red-400"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>
        )}

        {activeView === 'compare' && <ComparisonTCO />}
        {activeView === 'directory' && <PricingDirectory />}
        {activeView === 'radar' && <DemandRadar />}
        {activeView === 'partners' && <PartnerAdminQueue />}
      </main>

      <BriefIntakeModal />
      <AttributionFooter />

      {/* Toast Notifications */}
      {toast && (
        <div
          className={`fixed bottom-12 right-4 z-50 rounded-lg border px-3.5 py-2 text-xs font-medium shadow-panel backdrop-blur-md ${
            toast.tone === 'success'
              ? 'border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-500/50 dark:bg-emerald-500/20 dark:text-emerald-200'
              : toast.tone === 'warn'
              ? 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/50 dark:bg-amber-500/20 dark:text-amber-200'
              : 'border-hairline bg-panel text-ivory'
          }`}
        >
          {toast.message}
        </div>
      )}
    </div>
  );
}

export default function App() {
  // Apply saved theme immediately even on standalone /vendor-quote/:token and /partner-claim
  useEffect(() => {
    try {
      const saved = localStorage.getItem('esds_atlas_theme_v1');
      document.documentElement.classList.toggle('dark', saved === 'dark');
    } catch {
      // ignore
    }
  }, []);

  const pathname = typeof window !== 'undefined' ? window.location.pathname : '/';
  const vendorMatch = pathname.match(/^\/vendor-quote\/([^/]+)\/?$/);

  if (vendorMatch) {
    return <VendorQuotePage token={decodeURIComponent(vendorMatch[1])} />;
  }

  if (pathname === '/partner-claim' || pathname === '/partner-claim/') {
    return <PartnerClaimPage />;
  }

  return (
    <AtlasProvider>
      <AtlasShell />
    </AtlasProvider>
  );
}
