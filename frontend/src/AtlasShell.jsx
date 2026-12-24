import React, { Suspense, lazy, useEffect } from 'react';
import { ArrowRight, Scale, Trash2 } from 'lucide-react';
import { AtlasProvider, useAtlas } from './state/AtlasContext';
import AttributionFooter from './components/AttributionFooter';
import BriefIntakeModal from './components/BriefIntakeModal';
import ErrorBoundary from './components/ErrorBoundary';
import MapFilterBar from './components/MapFilterBar';
import MatchResultsRail from './components/MatchResultsRail';
import TopNavBar from './components/TopNavBar';

// The map and chart libraries are large, so each view loads when it is first opened
const WarRoomMap = lazy(() => import('./components/WarRoomMap'));
const FacilityDossier = lazy(() => import('./components/FacilityDossier'));
const ComparisonTCO = lazy(() => import('./components/ComparisonTCO'));
const RateCard = lazy(() => import('./components/RateCard'));
const SalesBilling = lazy(() => import('./components/SalesBilling'));
const GpuHealth = lazy(() => import('./components/GpuHealth'));
const PricingDirectory = lazy(() => import('./components/PricingDirectory'));
const DemandRadar = lazy(() => import('./components/DemandRadar'));
const PartnerAdminQueue = lazy(() => import('./components/PartnerAdminQueue'));

function View({ name, children }) {
  return (
    <ErrorBoundary name={name}>
      <Suspense
        fallback={
          <div role="status" className="flex h-full items-center justify-center bg-obsidian text-sm text-muted">
            Loading...
          </div>
        }
      >
        {children}
      </Suspense>
    </ErrorBoundary>
  );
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
    selectedFacilityId,
    setSelectedFacilityId,
  } = useAtlas();

  // Map keys: left/right arrows move between sites, Escape closes the dossier
  useEffect(() => {
    const onKeyDown = (e) => {
      if (activeView !== 'map' || briefModalOpen || document.querySelector('dialog[open]')) return;
      if (e.key === 'Escape' && selectedFacilityId) {
        setSelectedFacilityId(null);
        return;
      }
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
  }, [activeView, briefModalOpen, navigateSite, selectedFacilityId, setSelectedFacilityId]);

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-obsidian text-ivory">
      <TopNavBar />

      <main className="relative flex-1 overflow-hidden">
        {activeView === 'map' && (
          <div className="relative h-full w-full">
            <View name="The map">
              <WarRoomMap />
            </View>
            <MapFilterBar />
            <ErrorBoundary key={activeMatch?.brief_id} name="Match results" silent>
              <MatchResultsRail />
            </ErrorBoundary>
            {selectedFacilityId && (
              <ErrorBoundary key={selectedFacilityId} name="The dossier" silent>
                <Suspense fallback={null}>
                  <FacilityDossier />
                </Suspense>
              </ErrorBoundary>
            )}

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
                  aria-label="Clear shortlist"
                  className="text-muted hover:text-red-400"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>
        )}

        {activeView === 'compare' && (
          <View key="compare" name="TCO & Deal Room">
            <ComparisonTCO />
          </View>
        )}
        {activeView === 'rates' && (
          <View key="rates" name="The Rate Card">
            <RateCard />
          </View>
        )}
        {activeView === 'sales' && (
          <View key="sales" name="Sales & Billing">
            <SalesBilling />
          </View>
        )}
        {activeView === 'health' && (
          <View key="health" name="GPU Health">
            <GpuHealth />
          </View>
        )}
        {activeView === 'directory' && (
          <View key="directory" name="The Pricing Directory">
            <PricingDirectory />
          </View>
        )}
        {activeView === 'radar' && (
          <View key="radar" name="Demand Radar">
            <DemandRadar />
          </View>
        )}
        {activeView === 'partners' && (
          <View key="partners" name="Partner Ops">
            <PartnerAdminQueue />
          </View>
        )}
      </main>

      <BriefIntakeModal />
      <AttributionFooter />

      {/* Toast Notifications */}
      {toast && (
        <div
          role="status"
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

export default function AtlasApp() {
  return (
    <AtlasProvider>
      <AtlasShell />
    </AtlasProvider>
  );
}
