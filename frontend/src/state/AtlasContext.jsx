import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import { DEFAULT_BROKERAGE_DESK } from '../utils/brokerage';
import { LATENCY_HUBS } from '../utils/geo';
import { useAuth } from './AuthContext';

const AtlasContext = createContext(null);
const SHORTLIST_STORAGE_KEY = 'esds_atlas_shortlist_v1';
const THEME_STORAGE_KEY = 'esds_atlas_theme_v1';

export const DEFAULT_FILTERS = {
  buckets: [],
  country: '',
  gpu: '',
  energized_only: false,
  show_captive: false,
  show_depin: false,
  show_consumer: false,
  search: '',
};

export function AtlasProvider({ children }) {
  const { isOps, isDemo, user } = useAuth();
  // One saved shortlist per person, so people who share a browser don't see each other's
  const shortlistKey = isDemo ? SHORTLIST_STORAGE_KEY : `${SHORTLIST_STORAGE_KEY}_${user.user_id}`;
  const [activeView, setActiveView] = useState('map'); // 'map' | 'compare' | 'directory' | 'radar'
  const [filters, setFilters] = useState(DEFAULT_FILTERS);
  const [mapData, setMapData] = useState({ type: 'FeatureCollection', features: [], meta: null });
  const [mapLoading, setMapLoading] = useState(false);
  const [mapError, setMapError] = useState(null);

  const [selectedFacilityId, setSelectedFacilityId] = useState(null);
  const [navIndex, setNavIndex] = useState(0);
  const [flyTarget, setFlyTarget] = useState(null);
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem(THEME_STORAGE_KEY) === 'dark' ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  });
  const [showCityLabels, setShowCityLabels] = useState(false);
  const [latencyHub, setLatencyHub] = useState(null); // an entry of LATENCY_HUBS, or null when off

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // ignore
    }
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === 'light' ? 'dark' : 'light'));
  }, []);

  const [quoteSeed, setQuoteSeed] = useState(null); // a need priced on the Rate Card, on its way to a quote
  const [briefModalOpen, setBriefModalOpen] = useState(false);
  const [activeMatch, setActiveMatch] = useState(null); // MatchResponse from /api/briefs/match
  const [matchRailOpen, setMatchRailOpen] = useState(false);

  const [shortlistIds, setShortlistIds] = useState(() => {
    try {
      const saved = localStorage.getItem(shortlistKey);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed)) return parsed.slice(0, 5);
      }
    } catch {
      // ignore storage errors
    }
    return [];
  });

  const [activeRfqId, setActiveRfqId] = useState(null);
  const [pendingSubmissionsCount, setPendingSubmissionsCount] = useState(0);
  const [brokerageSeedRate, setBrokerageSeedRate] = useState(null);

  // 'client' hides partner wholesale rates everywhere; 'brokerage' is the internal desk.
  const [deskMode, setDeskModeState] = useState('client');
  const [brokerageDesk, setBrokerageDesk] = useState(DEFAULT_BROKERAGE_DESK);
  // True once the desk has been opened: client view then shows the ESDS client rate for
  // partner-live sites instead of "Enterprise Quote" (decision D1).
  const [clientRateEnabled, setClientRateEnabled] = useState(false);

  const setDeskMode = useCallback((mode) => {
    setDeskModeState(mode);
    if (mode === 'brokerage') setClientRateEnabled(true);
  }, []);
  const updateBrokerageDesk = useCallback((changes) => {
    setBrokerageDesk((prev) => ({ ...prev, ...changes }));
  }, []);

  useEffect(() => {
    api
      .getBrokerageDefaults()
      .then((res) =>
        setBrokerageDesk((prev) => (prev.fxEdited ? prev : { ...prev, fxRate: String(res.fx_usd_to_inr) }))
      )
      .catch(() => {});
  }, []);

  const [attribution, setAttribution] = useState(null);
  const [toast, setToast] = useState(null);

  const refreshPendingSubmissions = useCallback(async () => {
    if (!isOps) return;
    try {
      const res = await api.listPartnerSubmissions('pending_review');
      setPendingSubmissionsCount(Number(res.pending_count ?? res.count ?? 0));
    } catch {
      // ignore
    }
  }, [isOps]);

  const showToast = useCallback((message, tone = 'info') => {
    setToast({ id: Date.now(), message, tone });
    window.setTimeout(() => {
      setToast((prev) => (prev && Date.now() - prev.id >= 3400 ? null : prev));
    }, 3600);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(shortlistKey, JSON.stringify(shortlistIds));
    } catch {
      // ignore
    }
  }, [shortlistIds]);

  // Only the newest request may update the map, however slowly an older one answers
  const mapRequestRef = useRef(0);
  const fetchMap = useCallback(async (activeFilters) => {
    const requestId = ++mapRequestRef.current;
    setMapLoading(true);
    setMapError(null);
    try {
      const params = {
        buckets: activeFilters.buckets.length ? activeFilters.buckets.join(',') : undefined,
        country: activeFilters.country || undefined,
        gpu: activeFilters.gpu || undefined,
        energized_only: activeFilters.energized_only ? 'true' : undefined,
        show_captive: activeFilters.show_captive ? 'true' : undefined,
        show_depin: activeFilters.show_depin ? 'true' : undefined,
        show_consumer: activeFilters.show_consumer ? 'true' : undefined,
        search: activeFilters.search || undefined,
      };
      const data = await api.getMap(params);
      if (requestId !== mapRequestRef.current) return;
      setMapData(data);
      setNavIndex(0);
    } catch (err) {
      if (requestId === mapRequestRef.current) setMapError(err.message || 'Failed to load map data');
    } finally {
      if (requestId === mapRequestRef.current) setMapLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => fetchMap(filters), 120);
    return () => window.clearTimeout(timer);
  }, [filters, fetchMap]);

  const loadAttribution = useCallback(() => api.getAttribution().then(setAttribution).catch(() => {}), []);
  useEffect(() => {
    loadAttribution();
    refreshPendingSubmissions();
  }, [loadAttribution, refreshPendingSubmissions]);

  // A new data version changes the credit dates as well as the map
  const refreshMap = useCallback(() => {
    loadAttribution();
    return fetchMap(filters);
  }, [fetchMap, filters, loadAttribution]);

  const toggleBucket = useCallback((bucket) => {
    setFilters((prev) => {
      const exists = prev.buckets.includes(bucket);
      return {
        ...prev,
        buckets: exists ? prev.buckets.filter((b) => b !== bucket) : [...prev.buckets, bucket],
      };
    });
  }, []);

  const resetFilters = useCallback(() => {
    setFilters(DEFAULT_FILTERS);
  }, []);

  const toggleShortlist = useCallback(
    (facilityId) => {
      setShortlistIds((prev) => {
        if (prev.includes(facilityId)) {
          showToast(`Removed ${facilityId} from shortlist`, 'muted');
          return prev.filter((id) => id !== facilityId);
        }
        if (prev.length >= 5) {
          showToast('Shortlist holds up to 5 facilities for comparison.', 'warn');
          return prev;
        }
        showToast(`Added ${facilityId} to shortlist (${prev.length + 1}/5)`, 'success');
        return [...prev, facilityId];
      });
    },
    [showToast]
  );

  const loadTopMatchesIntoShortlist = useCallback(
    (matches, count = 4) => {
      const ids = matches.slice(0, count).map((m) => m.facility_id);
      setShortlistIds(ids);
      setActiveView('compare');
      showToast(`Loaded top ${ids.length} matched facilities into TCO Comparison`, 'success');
    },
    [showToast]
  );

  const focusFacility = useCallback((facilityId, coords = null, zoom = 6.2) => {
    setSelectedFacilityId(facilityId);
    if (coords && Array.isArray(coords) && coords.length === 2) {
      setFlyTarget({ lng: coords[0], lat: coords[1], zoom, ts: Date.now() });
    }
  }, []);

  // Zoomed out far enough to show the 100 ms ring
  const selectLatencyHub = useCallback((hubId) => {
    const hub = LATENCY_HUBS.find((h) => h.id === hubId) || null;
    setLatencyHub(hub);
    if (hub) setFlyTarget({ lng: hub.lng, lat: hub.lat, zoom: 2, ts: Date.now() });
  }, []);

  const navigateSite = useCallback(
    (delta) => {
      const feats = mapData.features || [];
      if (!feats.length) return;
      const next = (navIndex + delta + feats.length) % feats.length;
      setNavIndex(next);
      const feat = feats[next];
      const [lng, lat] = feat.geometry.coordinates;
      setSelectedFacilityId(feat.properties.facility_id);
      setFlyTarget({ lng, lat, zoom: 5.5, ts: Date.now() });
    },
    [mapData.features, navIndex]
  );

  const clearMatchMode = useCallback(() => {
    setActiveMatch(null);
    setMatchRailOpen(false);
    showToast('Cleared active match overlay', 'muted');
  }, [showToast]);

  const value = useMemo(
    () => ({
      activeView,
      setActiveView,
      quoteSeed,
      setQuoteSeed,
      filters,
      setFilters,
      toggleBucket,
      resetFilters,
      mapData,
      mapLoading,
      mapError,
      selectedFacilityId,
      setSelectedFacilityId,
      focusFacility,
      navIndex,
      setNavIndex,
      navigateSite,
      flyTarget,
      setFlyTarget,
      theme,
      setTheme,
      toggleTheme,
      showCityLabels,
      setShowCityLabels,
      latencyHub,
      selectLatencyHub,
      briefModalOpen,
      setBriefModalOpen,
      activeMatch,
      setActiveMatch,
      matchRailOpen,
      setMatchRailOpen,
      clearMatchMode,
      shortlistIds,
      setShortlistIds,
      toggleShortlist,
      loadTopMatchesIntoShortlist,
      activeRfqId,
      setActiveRfqId,
      pendingSubmissionsCount,
      refreshPendingSubmissions,
      refreshMap,
      brokerageSeedRate,
      setBrokerageSeedRate,
      deskMode,
      setDeskMode,
      brokerageDesk,
      updateBrokerageDesk,
      clientRateEnabled,
      setClientRateEnabled,
      attribution,
      toast,
      showToast,
    }),
    [
      activeView,
      quoteSeed,
      filters,
      toggleBucket,
      resetFilters,
      mapData,
      mapLoading,
      mapError,
      selectedFacilityId,
      focusFacility,
      navIndex,
      navigateSite,
      flyTarget,
      theme,
      toggleTheme,
      showCityLabels,
      latencyHub,
      selectLatencyHub,
      briefModalOpen,
      activeMatch,
      matchRailOpen,
      clearMatchMode,
      shortlistIds,
      toggleShortlist,
      loadTopMatchesIntoShortlist,
      activeRfqId,
      pendingSubmissionsCount,
      refreshPendingSubmissions,
      refreshMap,
      brokerageSeedRate,
      deskMode,
      setDeskMode,
      brokerageDesk,
      updateBrokerageDesk,
      clientRateEnabled,
      attribution,
      toast,
      showToast,
    ]
  );

  return <AtlasContext.Provider value={value}>{children}</AtlasContext.Provider>;
}

export function useAtlas() {
  const ctx = useContext(AtlasContext);
  if (!ctx) throw new Error('useAtlas must be used inside AtlasProvider');
  return ctx;
}
