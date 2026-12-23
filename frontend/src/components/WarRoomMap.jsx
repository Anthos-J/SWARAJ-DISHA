import React, { useEffect, useMemo, useRef, useState } from 'react';
import maplibregl from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-csp-worker.js?url';
import { Layers, X } from 'lucide-react';
import { useAtlas } from '../state/AtlasContext';
import { BUCKET_META, formatMw, formatRate, getBucketMeta } from '../utils/formatters';
import { LATENCY_RINGS, buildLatencyRings, buildPrecisionRing, latencyNote } from '../utils/geo';

if (typeof maplibregl.setWorkerUrl === 'function') {
  maplibregl.setWorkerUrl(workerUrl);
}

const CARTO_STYLES = {
  light: 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json',
  dark: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json',
};

const OPENFREEMAP_STYLES = {
  light: 'https://tiles.openfreemap.org/styles/positron',
  dark: 'https://tiles.openfreemap.org/styles/dark',
};

// Last resort when no map server answers: a plain background, so pins and rings still work
const PLAIN_STYLE = {
  version: 8,
  sources: {},
  layers: [{ id: 'background', type: 'background', paint: {} }],
};
const PLAIN_STEP = 2;

// The map is rebuilt each time its view opens, so remember which move was already made
let lastFlownTs = 0;

const STYLE_TIMEOUT_MS = 6000;

// Steps: 0 = CARTO, 1 = OpenFreeMap, 2 = plain background
function getStyle(theme, step) {
  if (step >= PLAIN_STEP) return PLAIN_STYLE;
  if (step === 1) return OPENFREEMAP_STYLES[theme] || OPENFREEMAP_STYLES.light;
  const base = CARTO_STYLES[theme] || CARTO_STYLES.light;
  const key = (import.meta.env.VITE_CARTO_API_KEY || '').trim();
  return key ? `${base}?key=${encodeURIComponent(key)}` : base;
}

const MAP_PALETTES = {
  light: {
    land: '#F2F3F5',
    ocean: '#D4DCE6',
    waterway: '#C5D0DE',
    countryBorder: '#B8C2CE',
    countryBorderWidth: 1.0,
    countryBorderOpacity: 0.9,
    subBorder: '#CFD6DF',
    countryLabel: '#6E7785',
    countryLabelOpacity: 0.85,
    cityLabel: '#475569',
    labelHalo: '#F2F3F5',
    pinStroke: '#FFFFFF',
    pinSelectedStroke: '#0F172A',
    arcColor: '#B48A3E',
    ringColor: '#B48A3E',
    latencyInk: '#334155',
    rankLabelText: '#0F172A',
    rankLabelHalo: '#FFFFFF',
    esdsColor: '#16A34A',
    buckets: {
      esds_native: '#16A34A',
      sovereign_ai_factory: '#D97706',
      neocloud: '#2563EB',
      hyperscaler: '#DC2626',
      turnkey_oem: '#7C3AED',
      colocation_shell: '#78716C',
      captive_intel: '#94A3B8',
      depin_marketplace: '#94A3B8',
      consumer_only_cloud: '#94A3B8',
      fallback: '#94A3B8',
    },
  },
  dark: {
    land: '#24221F',
    ocean: '#0B0A0A',
    waterway: '#161412',
    countryBorder: '#44403B',
    countryBorderWidth: 1.0,
    countryBorderOpacity: 0.85,
    subBorder: '#322E2A',
    countryLabel: '#A69F95',
    countryLabelOpacity: 0.72,
    cityLabel: '#C4BEB5',
    labelHalo: '#24221F',
    pinStroke: '#141311',
    pinSelectedStroke: '#F5F2EB',
    arcColor: '#D6B472',
    ringColor: '#D6B472',
    latencyInk: '#E7E1D6',
    rankLabelText: '#F5F2EB',
    rankLabelHalo: '#0B0A0A',
    esdsColor: '#10B981',
    buckets: {
      esds_native: '#10B981',
      sovereign_ai_factory: '#F59E0B',
      neocloud: '#38BDF8',
      hyperscaler: '#EF4444',
      turnkey_oem: '#A78BFA',
      colocation_shell: '#A8A29E',
      captive_intel: '#64748B',
      depin_marketplace: '#64748B',
      consumer_only_cloud: '#64748B',
      fallback: '#64748B',
    },
  },
};

function buildBucketColorExpr(theme) {
  const b = (MAP_PALETTES[theme] || MAP_PALETTES.light).buckets;
  return [
    'match',
    ['get', 'supply_bucket'],
    'esds_native', b.esds_native,
    'sovereign_ai_factory', b.sovereign_ai_factory,
    'neocloud', b.neocloud,
    'hyperscaler', b.hyperscaler,
    'turnkey_oem', b.turnkey_oem,
    'colocation_shell', b.colocation_shell,
    'captive_intel', b.captive_intel,
    'depin_marketplace', b.depin_marketplace,
    'consumer_only_cloud', b.consumer_only_cloud,
    b.fallback,
  ];
}

const ENGLISH_TEXT_EXPR = [
  'coalesce',
  ['get', 'name:en'],
  ['get', 'name_en'],
  ['get', 'name:latin'],
  ['get', 'name'],
];

const latencyLineId = (ms) => `latency-line-${ms}`;

const OUR_LAYER_IDS = new Set([
  'latency-fill',
  ...LATENCY_RINGS.map((r) => latencyLineId(r.ms)),
  'latency-labels',
  'split-arc-glow',
  'split-arc-line',
  'precision-ring-fill',
  'precision-ring-stroke',
  'match-halos',
  'facilities-circles',
  'match-labels',
]);

function safeSetPaint(map, id, prop, val) {
  try {
    map.setPaintProperty(id, prop, val);
  } catch {
    // ignore unsupported paint properties
  }
}

function safeSetLayout(map, id, prop, val) {
  try {
    map.setLayoutProperty(id, prop, val);
  } catch {
    // ignore unsupported layout properties
  }
}

function safeSetZoomRange(map, id, minZoom, maxZoom = 24) {
  try {
    map.setLayerZoomRange(id, minZoom, maxZoom);
  } catch {
    // ignore
  }
}

/**
 * Distinct Land vs. Ocean cartography styling + strict sub-national & label declutter.
 * Works across CARTO Positron, CARTO Dark Matter, and OpenFreeMap fallbacks.
 */
function applyCartography(map, theme = 'light', showCityLabels = false) {
  const style = map.getStyle();
  if (!style || !Array.isArray(style.layers)) return;
  const pal = MAP_PALETTES[theme] || MAP_PALETTES.light;

  for (const layer of style.layers) {
    const id = layer.id;
    if (OUR_LAYER_IDS.has(id)) continue;

    const idL = id.toLowerCase();
    const srcL = String(layer['source-layer'] || '').toLowerCase();
    const type = layer.type;
    const filterStr = JSON.stringify(layer.filter || '').toLowerCase();

    // 1. Background IS the landmass! Keep unmistakably distinct from ocean water.
    if (type === 'background') {
      safeSetPaint(map, id, 'background-color', pal.land);
      continue;
    }

    if (type === 'fill') {
      if (
        /(water|ocean|sea|lake|river|reservoir|basin)/.test(idL) ||
        srcL === 'water'
      ) {
        safeSetPaint(map, id, 'fill-color', pal.ocean);
        safeSetPaint(map, id, 'fill-outline-color', pal.ocean);
        continue;
      }
      if (/(building|structure)/.test(idL) || srcL === 'building') {
        safeSetZoomRange(map, id, 8, 24);
        continue;
      }
      if (
        /(land|earth|park|wood|forest|grass|scrub|wetland|glacier|ice|sand|cemetery|residential|industrial|commercial|hospital|school)/.test(
          idL
        ) ||
        /(landcover|landuse|park)/.test(srcL)
      ) {
        safeSetPaint(map, id, 'fill-color', pal.land);
        if (/(residential|industrial|commercial|urban|landuse|park|cemetery|school|hospital)/.test(idL)) {
          safeSetZoomRange(map, id, 8, 24);
        }
        continue;
      }
    }

    if (type === 'fill-extrusion') {
      safeSetZoomRange(map, id, 10, 24);
      continue;
    }

    // 2. Lines: Crisp country borders only below zoom 6; waterways cleanly tinted
    if (type === 'line') {
      const isBoundary =
        /(boundary|admin|border)/.test(idL) || /(boundary|admin)/.test(srcL);
      if (isBoundary) {
        const isSubNational =
          /(state|province|region|oblast|county|sub|disputed|maritime|admin[_-]?[13456789]|boundary[_-]?[3456789])/.test(
            idL
          ) ||
          (filterStr.includes('admin_level') &&
            !(/admin_level["',:\s]+2\b/.test(filterStr) && !/[3456789]/.test(filterStr)));

        if (isSubNational) {
          // Hide state/province/oblast spiderwebs below zoom 6
          safeSetZoomRange(map, id, 6, 24);
          safeSetPaint(map, id, 'line-color', pal.subBorder);
          safeSetPaint(map, id, 'line-opacity', 0.45);
          safeSetPaint(map, id, 'line-width', 0.6);
        } else {
          safeSetZoomRange(map, id, 0, 24);
          safeSetPaint(map, id, 'line-color', pal.countryBorder);
          safeSetPaint(
            map,
            id,
            'line-opacity',
            idL.includes('outline') ? 0.25 : pal.countryBorderOpacity
          );
          safeSetPaint(
            map,
            id,
            'line-width',
            idL.includes('outline') ? 1.5 : pal.countryBorderWidth
          );
        }
        continue;
      }

      if (/(water|river|canal|stream|waterway)/.test(idL) || srcL === 'waterway') {
        safeSetPaint(map, id, 'line-color', pal.waterway);
        safeSetZoomRange(map, id, 6, 24);
        continue;
      }

      if (
        /(road|highway|street|path|track|rail|transit|bridge|tunnel|ferry|aeroway|transportation|minor|service|casing|link)/.test(
          idL
        ) ||
        /(transportation|aeroway|road)/.test(srcL)
      ) {
        safeSetZoomRange(map, id, 8, 24);
        continue;
      }
    }

    // 3. Labels: Country names only below zoom 6 by default; English single-line only
    if (type === 'symbol') {
      const hasText = Boolean(layer.layout && layer.layout['text-field'] !== undefined);
      if (!hasText) {
        safeSetZoomRange(map, id, 8, 24);
        continue;
      }

      const isCountry = /(country)/.test(idL) && !/(state|province|sub)/.test(idL);
      const isContinent = /(continent)/.test(idL);
      const isStateOrSub = /(state|province|oblast|region|subnational|admin[_-]?[134])/.test(idL);
      const isMarineOrPoi =
        /(marine|ocean|sea|water_name|watername|waterway_label|poi|transit|airport|aerodrome|road|highway|shield|housenumber|street|park|mountain|peak|other|island)/.test(
          idL
        ) ||
        /(poi|water_name|transportation_name|mountain_peak|aerodrome_label)/.test(srcL);
      const isMinorPlace =
        /(town|village|hamlet|suburb|neighbour|neighborhood|locality|quarter|isolated)/.test(idL);
      const isMajorCity =
        /(place|city|capital|settlement|label_city)/.test(idL) &&
        !isStateOrSub &&
        !isCountry &&
        !isContinent &&
        !isMinorPlace;

      if (isContinent) {
        safeSetLayout(map, id, 'visibility', 'none');
        continue;
      }

      if (isCountry) {
        safeSetLayout(map, id, 'visibility', 'visible');
        safeSetLayout(map, id, 'text-field', ENGLISH_TEXT_EXPR);
        safeSetLayout(map, id, 'text-transform', 'uppercase');
        safeSetLayout(map, id, 'text-letter-spacing', 0.08);
        safeSetLayout(map, id, 'text-max-width', 14);
        safeSetPaint(map, id, 'text-color', pal.countryLabel);
        safeSetPaint(map, id, 'text-opacity', pal.countryLabelOpacity);
        safeSetPaint(map, id, 'text-halo-color', pal.labelHalo);
        safeSetPaint(map, id, 'text-halo-width', theme === 'light' ? 1.5 : 1.3);
        safeSetZoomRange(map, id, 1, 9);
        continue;
      }

      if (isMajorCity) {
        safeSetLayout(map, id, 'visibility', 'visible');
        safeSetLayout(map, id, 'text-field', ENGLISH_TEXT_EXPR);
        safeSetLayout(map, id, 'text-max-width', 12);
        safeSetPaint(map, id, 'text-color', pal.cityLabel);
        safeSetPaint(map, id, 'text-opacity', showCityLabels ? 0.85 : 0.7);
        safeSetPaint(map, id, 'text-halo-color', pal.labelHalo);
        safeSetPaint(map, id, 'text-halo-width', 1.3);
        safeSetZoomRange(map, id, showCityLabels ? 2.5 : 6, 24);
        continue;
      }

      // States, marine, roads, POIs, minor places -> strictly hidden below zoom 6
      safeSetLayout(map, id, 'text-field', ENGLISH_TEXT_EXPR);
      safeSetZoomRange(map, id, isMinorPlace ? 7 : 6, 24);
      safeSetPaint(map, id, 'text-color', pal.countryLabel);
      safeSetPaint(map, id, 'text-halo-color', pal.labelHalo);
      safeSetPaint(map, id, 'text-halo-width', 1.2);
    }
  }
}

function buildCurvedArcGeoJSON(splitPlan) {
  if (!splitPlan?.arc_geojson?.geometry?.coordinates) {
    return { type: 'FeatureCollection', features: [] };
  }
  const [start, end] = splitPlan.arc_geojson.geometry.coordinates;
  const [lng1, lat1] = start;
  const [lng2, lat2] = end;
  const steps = 40;
  const midLng = (lng1 + lng2) / 2;
  const midLat = (lat1 + lat2) / 2;
  const dist = Math.hypot(lng2 - lng1, lat2 - lat1);
  const ctrlLat = Math.max(-72, Math.min(76, midLat + Math.min(28, dist * 0.22)));

  const coords = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const inv = 1 - t;
    coords.push([
      inv * inv * lng1 + 2 * inv * t * midLng + t * t * lng2,
      inv * inv * lat1 + 2 * inv * t * ctrlLat + t * t * lat2,
    ]);
  }
  return {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: coords },
        properties: splitPlan.arc_geojson.properties || {},
      },
    ],
  };
}

function ensureOverlayLayers(map, theme, facData, arcData, ringData, latencyData) {
  const pal = MAP_PALETTES[theme] || MAP_PALETTES.light;

  // Latency rings go in first, so every pin and arc is drawn above them
  if (!map.getSource('latency-rings')) {
    map.addSource('latency-rings', { type: 'geojson', data: latencyData });
  } else {
    map.getSource('latency-rings').setData(latencyData);
  }
  if (!map.getLayer('latency-fill')) {
    map.addLayer({
      id: 'latency-fill',
      type: 'fill',
      source: 'latency-rings',
      filter: ['==', ['get', 'part'], 'fill'],
      // No antialiasing: it would outline the band's edge at the map's top and ±180°
      paint: { 'fill-color': pal.latencyInk, 'fill-opacity': 0.045, 'fill-antialias': false },
    });
  }
  LATENCY_RINGS.forEach(({ ms, dash }) => {
    if (map.getLayer(latencyLineId(ms))) return;
    map.addLayer({
      id: latencyLineId(ms),
      type: 'line',
      source: 'latency-rings',
      filter: ['all', ['==', ['get', 'part'], 'edge'], ['==', ['get', 'ms'], ms]],
      paint: {
        'line-color': pal.latencyInk,
        'line-width': 1.5,
        'line-opacity': 0.75,
        ...(dash && { 'line-dasharray': dash }),
      },
    });
  });
  if (!map.getLayer('latency-labels')) {
    map.addLayer({
      id: 'latency-labels',
      type: 'symbol',
      source: 'latency-rings',
      filter: ['==', ['get', 'part'], 'label'],
      layout: {
        'text-field': ['get', 'label'],
        'text-size': 11,
        'text-allow-overlap': true,
        'text-ignore-placement': true,
      },
      paint: {
        'text-color': pal.latencyInk,
        'text-halo-color': pal.labelHalo,
        'text-halo-width': 2.5,
      },
    });
  }

  if (!map.getSource('precision-ring')) {
    map.addSource('precision-ring', { type: 'geojson', data: ringData });
  } else {
    map.getSource('precision-ring').setData(ringData);
  }
  if (!map.getLayer('precision-ring-fill')) {
    map.addLayer({
      id: 'precision-ring-fill',
      type: 'fill',
      source: 'precision-ring',
      paint: { 'fill-color': pal.ringColor, 'fill-opacity': 0.08 },
    });
  }
  if (!map.getLayer('precision-ring-stroke')) {
    map.addLayer({
      id: 'precision-ring-stroke',
      type: 'line',
      source: 'precision-ring',
      paint: {
        'line-color': pal.ringColor,
        'line-opacity': 0.65,
        'line-width': 1.5,
        'line-dasharray': [4, 3],
      },
    });
  }

  if (!map.getSource('split-arc')) {
    map.addSource('split-arc', { type: 'geojson', data: arcData });
  } else {
    map.getSource('split-arc').setData(arcData);
  }
  if (!map.getLayer('split-arc-glow')) {
    map.addLayer({
      id: 'split-arc-glow',
      type: 'line',
      source: 'split-arc',
      paint: { 'line-color': pal.arcColor, 'line-width': 5, 'line-opacity': 0.22, 'line-blur': 3 },
    });
  }
  if (!map.getLayer('split-arc-line')) {
    map.addLayer({
      id: 'split-arc-line',
      type: 'line',
      source: 'split-arc',
      paint: {
        'line-color': pal.arcColor,
        'line-width': 2.4,
        'line-dasharray': [3, 2],
        'line-opacity': 0.95,
      },
    });
  }

  if (!map.getSource('facilities')) {
    map.addSource('facilities', { type: 'geojson', data: facData });
  } else {
    map.getSource('facilities').setData(facData);
  }

  // Active Match Mode Top-5 highlight ring (hidden completely at rest)
  if (!map.getLayer('match-halos')) {
    map.addLayer({
      id: 'match-halos',
      type: 'circle',
      source: 'facilities',
      filter: ['==', ['get', 'is_top5'], 1],
      paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 2, 10, 5, 11.5, 9, 13],
        'circle-color': [
          'case',
          ['==', ['get', 'supply_bucket'], 'esds_native'],
          pal.esdsColor,
          pal.arcColor,
        ],
        'circle-opacity': 0.2,
        'circle-stroke-width': 1.8,
        'circle-stroke-color': [
          'case',
          ['==', ['get', 'supply_bucket'], 'esds_native'],
          pal.esdsColor,
          pal.arcColor,
        ],
        'circle-stroke-opacity': 0.85,
      },
    });
  }

  // Uniform normal-sized solid dots for EVERY bucket (ESDS same size, sorted on top)
  if (!map.getLayer('facilities-circles')) {
    map.addLayer({
      id: 'facilities-circles',
      type: 'circle',
      source: 'facilities',
      layout: {
        'circle-sort-key': [
          'case',
          ['==', ['get', 'is_matched'], 1],
          20,
          ['==', ['get', 'supply_bucket'], 'esds_native'],
          10,
          ['==', ['get', 'is_matchable'], 1],
          5,
          1,
        ],
      },
      paint: {
        // MapLibre requires ['zoom'] interpolate at top level, with feature ['case'] inside each stop
        'circle-radius': [
          'interpolate',
          ['linear'],
          ['zoom'],
          2, ['case', ['==', ['get', 'is_selected'], 1], 6, 5],
          5, ['case', ['==', ['get', 'is_selected'], 1], 7, 6],
          9, ['case', ['==', ['get', 'is_selected'], 1], 8, 7],
        ],
        'circle-color': buildBucketColorExpr(theme),
        'circle-opacity': [
          'case',
          ['==', ['get', 'has_match_mode'], 1],
          ['case', ['==', ['get', 'is_matched'], 1], 0.95, 0.18],
          0.95,
        ],
        'circle-stroke-width': [
          'case',
          ['==', ['get', 'is_selected'], 1],
          2.5,
          1.5,
        ],
        'circle-stroke-color': [
          'case',
          ['==', ['get', 'is_selected'], 1],
          pal.pinSelectedStroke,
          pal.pinStroke,
        ],
        'circle-stroke-opacity': [
          'case',
          ['==', ['get', 'has_match_mode'], 1],
          ['case', ['==', ['get', 'is_matched'], 1], 1, 0.25],
          1,
        ],
      },
    });
  }

  // Top-5 rank labels (#1..#5) during Match Mode only
  if (!map.getLayer('match-labels')) {
    map.addLayer({
      id: 'match-labels',
      type: 'symbol',
      source: 'facilities',
      filter: ['==', ['get', 'is_top5'], 1],
      layout: {
        'text-field': ['get', 'match_label'],
        'text-size': 10.5,
        'text-offset': [0, -1.6],
        'text-allow-overlap': true,
        'text-ignore-placement': true,
      },
      paint: {
        'text-color': pal.rankLabelText,
        'text-halo-color': pal.rankLabelHalo,
        'text-halo-width': 2.0,
      },
    });
  }
}

export default function WarRoomMap() {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const styleReadyRef = useRef(false);
  const styleStepRef = useRef({ light: 0, dark: 0 });
  const styleTimerRef = useRef(null);
  const initialThemeRef = useRef(null);
  const loadStyleRef = useRef(null);

  const {
    mapData,
    setSelectedFacilityId,
    selectedFacilityId,
    activeMatch,
    matchRailOpen,
    flyTarget,
    theme,
    showCityLabels,
    latencyHub,
    shortlistIds,
  } = useAtlas();

  if (initialThemeRef.current === null) initialThemeRef.current = theme;

  const [multiPicker, setMultiPicker] = useState(null);
  const [hoverTip, setHoverTip] = useState(null);
  const [mapReady, setMapReady] = useState(false);
  const [plainMap, setPlainMap] = useState(false);

  const enrichedGeoJSON = useMemo(() => {
    const matchLookup = new Map();
    if (activeMatch?.matches) {
      activeMatch.matches.forEach((m) => matchLookup.set(m.facility_id, m.rank));
    }
    const features = (mapData?.features || []).map((f) => {
      const fid = f.properties.facility_id;
      const rank = matchLookup.get(fid) || 0;
      return {
        ...f,
        properties: {
          ...f.properties,
          match_rank: rank,
          is_top5: rank >= 1 && rank <= 5 ? 1 : 0,
          is_matched: rank > 0 ? 1 : 0,
          match_label: rank >= 1 && rank <= 5 ? `#${rank}` : '',
          has_match_mode: activeMatch ? 1 : 0,
          is_selected: fid === selectedFacilityId ? 1 : 0,
        },
      };
    });
    return { type: 'FeatureCollection', features };
  }, [mapData, activeMatch, selectedFacilityId]);

  const arcGeoJSON = useMemo(
    () => buildCurvedArcGeoJSON(activeMatch?.split_plan),
    [activeMatch]
  );

  const precisionRingGeoJSON = useMemo(() => {
    if (!selectedFacilityId) return { type: 'FeatureCollection', features: [] };
    const hit = (mapData?.features || []).find(
      (f) => f.properties?.facility_id === selectedFacilityId
    );
    return buildPrecisionRing(hit?.properties);
  }, [selectedFacilityId, mapData]);

  const latencyGeoJSON = useMemo(() => buildLatencyRings(latencyHub), [latencyHub]);

  const latestRef = useRef({
    enrichedGeoJSON,
    arcGeoJSON,
    precisionRingGeoJSON,
    latencyGeoJSON,
    theme,
    showCityLabels,
  });
  latestRef.current = {
    enrichedGeoJSON,
    arcGeoJSON,
    precisionRingGeoJSON,
    latencyGeoJSON,
    theme,
    showCityLabels,
  };

  // Create MapLibre instance once
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const startTheme = initialThemeRef.current || 'light';
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: getStyle(startTheme, 0),
      center: [55, 22],
      zoom: 2.2,
      minZoom: 1.6,
      maxZoom: 15,
      renderWorldCopies: true,
      attributionControl: false,
    });

    // Safe vertical pan clamp without triggering MapLibre v5 ±180° maxBounds matrix bug
    let clampingLat = false;
    map.on('move', () => {
      if (clampingLat) return;
      const c = map.getCenter();
      if (c.lat > 72 || c.lat < -58) {
        clampingLat = true;
        map.setCenter([c.lng, Math.max(-58, Math.min(72, c.lat))]);
        clampingLat = false;
      }
    });

    map.addControl(new maplibregl.AttributionControl({ compact: true }), 'bottom-right');
    map.addControl(new maplibregl.NavigationControl({ showCompass: true }), 'bottom-right');

    const handleStyleLoad = () => {
      styleReadyRef.current = true;
      window.clearTimeout(styleTimerRef.current);
      setPlainMap(styleStepRef.current[latestRef.current.theme] >= PLAIN_STEP);
      const {
        enrichedGeoJSON: fac,
        arcGeoJSON: arc,
        precisionRingGeoJSON: ring,
        latencyGeoJSON: latency,
        theme: t,
        showCityLabels: sc,
      } = latestRef.current;
      applyCartography(map, t, sc);
      ensureOverlayLayers(map, t, fac, arc, ring, latency);
      setMapReady(true);
    };

    map.on('style.load', handleStyleLoad);

    // Move to the next map source when one fails, or takes too long, before its style loads
    const tryNextStyle = () => {
      const currentTheme = latestRef.current.theme || 'light';
      if (styleReadyRef.current || styleStepRef.current[currentTheme] >= PLAIN_STEP) return;
      styleStepRef.current[currentTheme] += 1;
      loadStyleRef.current(currentTheme);
    };
    loadStyleRef.current = (nextTheme) => {
      map.setStyle(getStyle(nextTheme, styleStepRef.current[nextTheme]));
      startStyleTimer();
    };
    const startStyleTimer = () => {
      window.clearTimeout(styleTimerRef.current);
      styleTimerRef.current = window.setTimeout(tryNextStyle, STYLE_TIMEOUT_MS);
    };
    startStyleTimer();
    map.on('error', tryNextStyle);

    map.on('click', (e) => {
      if (!styleReadyRef.current || !map.getLayer('facilities-circles')) return;
      const bbox = [
        [e.point.x - 8, e.point.y - 8],
        [e.point.x + 8, e.point.y + 8],
      ];
      const rawFeatures = map.queryRenderedFeatures(bbox, {
        layers: ['facilities-circles'],
      });
      if (!rawFeatures || rawFeatures.length === 0) {
        setMultiPicker(null);
        return;
      }
      const seen = new Set();
      const unique = [];
      for (const feat of rawFeatures) {
        const fid = feat.properties?.facility_id;
        if (fid && !seen.has(fid)) {
          seen.add(fid);
          unique.push(feat.properties);
        }
      }
      if (unique.length === 1) {
        setMultiPicker(null);
        setSelectedFacilityId(unique[0].facility_id);
      } else if (unique.length > 1) {
        const rect = containerRef.current?.getBoundingClientRect();
        const maxW = rect ? rect.width : 1000;
        const maxH = rect ? rect.height : 700;
        const x = Math.min(Math.max(16, e.point.x + 12), maxW - 310);
        const y = Math.min(Math.max(108, e.point.y - 10), maxH - (60 + unique.length * 64));
        setMultiPicker({ x, y, items: unique });
      }
    });

    map.on('mousemove', (e) => {
      if (!styleReadyRef.current || !map.getLayer('facilities-circles')) return;
      const hits = map.queryRenderedFeatures(
        [
          [e.point.x - 5, e.point.y - 5],
          [e.point.x + 5, e.point.y + 5],
        ],
        { layers: ['facilities-circles'] }
      );
      if (hits && hits.length > 0) {
        map.getCanvas().style.cursor = 'pointer';
        const seen = new Set();
        hits.forEach((h) => h.properties?.facility_id && seen.add(h.properties.facility_id));
        // The tooltip is at most 260 px wide and about 70 px tall; keep all of it on the map
        const { clientWidth, clientHeight } = map.getContainer();
        setHoverTip({
          x: Math.max(4, Math.min(e.point.x + 14, clientWidth - 268)),
          y: Math.max(4, Math.min(e.point.y - 12, clientHeight - 78)),
          props: hits[0].properties,
          hitCount: seen.size,
        });
      } else {
        map.getCanvas().style.cursor = '';
        setHoverTip(null);
      }
    });

    map.on('mouseleave', 'facilities-circles', () => {
      map.getCanvas().style.cursor = '';
      setHoverTip(null);
    });

    mapRef.current = map;

    return () => {
      window.clearTimeout(styleTimerRef.current);
      map.remove();
      mapRef.current = null;
      styleReadyRef.current = false;
    };
  }, [setSelectedFacilityId]);

  // Switch CARTO Positron <-> Dark Matter basemap when theme toggles
  const appliedThemeRef = useRef(initialThemeRef.current);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || appliedThemeRef.current === theme) return;
    appliedThemeRef.current = theme;
    styleReadyRef.current = false;
    setMapReady(false);
    loadStyleRef.current(theme);
  }, [theme]);

  const retryBaseMap = () => {
    styleStepRef.current = { light: 0, dark: 0 };
    styleReadyRef.current = false;
    setPlainMap(false);
    setMapReady(false);
    loadStyleRef.current(theme);
  };

  // Toggle city labels instantly without reloading style JSON
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !styleReadyRef.current) return;
    applyCartography(map, theme, showCityLabels);
  }, [showCityLabels, theme, mapReady]);

  // Sync facility GeoJSON
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const src = map.getSource('facilities');
    if (src) src.setData(enrichedGeoJSON);
  }, [enrichedGeoJSON, mapReady]);

  // Sync precision uncertainty ring
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const src = map.getSource('precision-ring');
    if (src) src.setData(precisionRingGeoJSON);
  }, [precisionRingGeoJSON, mapReady]);

  // Sync latency rings
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const src = map.getSource('latency-rings');
    if (src) src.setData(latencyGeoJSON);
  }, [latencyGeoJSON, mapReady]);

  // Sync Hybrid Split Arc & fit bounds
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const arcSrc = map.getSource('split-arc');
    if (arcSrc) arcSrc.setData(arcGeoJSON);

    if (activeMatch?.split_plan?.arc_geojson?.geometry?.coordinates) {
      const [c1, c2] = activeMatch.split_plan.arc_geojson.geometry.coordinates;
      const bounds = new maplibregl.LngLatBounds();
      bounds.extend(c1);
      bounds.extend(c2);
      map.fitBounds(bounds, {
        padding: { top: 120, bottom: 80, left: 420, right: 100 },
        maxZoom: 4.2,
        duration: 1000,
      });
    } else if (activeMatch?.matches?.length) {
      const bounds = new maplibregl.LngLatBounds();
      activeMatch.matches.slice(0, 5).forEach((m) => bounds.extend([m.lng, m.lat]));
      map.fitBounds(bounds, {
        padding: { top: 120, bottom: 90, left: 420, right: 120 },
        maxZoom: 5.2,
        duration: 900,
      });
    }
  }, [arcGeoJSON, activeMatch, mapReady]);

  // Smooth flyTo on keyboard nav or card click
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !flyTarget || flyTarget.ts === lastFlownTs) return;
    lastFlownTs = flyTarget.ts;
    map.flyTo({
      center: [flyTarget.lng, flyTarget.lat],
      zoom: flyTarget.zoom || 5.5,
      speed: 1.2,
      essential: true,
    });
  }, [flyTarget, mapReady]);

  const hoverLatency = latencyNote(latencyHub, hoverTip?.props);
  const bgFallback = theme === 'light' ? '#D4DCE6' : '#0B0A0A';

  return (
    <div className="relative h-full w-full" style={{ backgroundColor: bgFallback }}>
      <div ref={containerRef} className="h-full w-full" />

      {plainMap && (
        <div
          role="status"
          className="absolute bottom-28 right-14 z-20 flex items-center gap-3 rounded-lg border border-hairline bg-panel px-3 py-2 text-[11px] text-ivory shadow-panel"
        >
          <span>Background map unavailable. Site positions are still correct.</span>
          <button onClick={retryBaseMap} className="font-medium text-champagne hover:underline">
            Try again
          </button>
        </div>
      )}

      {/* Hover Tooltip */}
      {hoverTip && !multiPicker && (
        <div
          className="pointer-events-none absolute z-20 max-w-[260px] rounded-lg border border-hairline bg-panel/95 px-2.5 py-1.5 shadow-panel backdrop-blur-md"
          style={{ left: hoverTip.x, top: hoverTip.y }}
        >
          {hoverTip.hitCount > 1 || Number(hoverTip.props.overlap_count) > 1 ? (
            <>
              <div className="truncate text-[11px] font-semibold text-ivory">
                {hoverTip.props.site_name}
              </div>
              <div className="text-[10px] font-medium text-champagne">
                +{Math.max(1, (Number(hoverTip.props.overlap_count) || hoverTip.hitCount) - 1)} other site(s) at this hub · Click to choose
              </div>
            </>
          ) : (
            <>
              <div className="truncate text-[11px] font-semibold text-ivory">
                {hoverTip.props.site_name}
              </div>
              <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                <span>{getBucketMeta(hoverTip.props.supply_bucket).short}</span>
                <span>·</span>
                <span className="font-mono font-medium text-champagne">
                  {hoverTip.props.min_clean_usd_hr != null
                    ? formatRate(hoverTip.props.min_clean_usd_hr)
                    : formatMw(hoverTip.props.energized_mw)}
                </span>
                {Boolean(hoverTip.props.has_live_overlay) && (
                  <span className="rounded bg-emerald-100 px-1 py-0.2 font-mono text-[9px] font-semibold text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-300">
                    Partner-Verified Live
                  </span>
                )}
              </div>
            </>
          )}
          {hoverLatency && <div className="text-[10px] text-ivory">{hoverLatency}</div>}
        </div>
      )}

      {/* Multi-Pin Overlapping Metro Selector Popover */}
      {multiPicker && (
        <div
          className="absolute z-30 w-[290px] rounded-xl border border-champagne/60 bg-panel/98 p-2.5 shadow-panel backdrop-blur-xl"
          style={{ left: multiPicker.x, top: multiPicker.y }}
          onKeyDown={(e) => {
            if (e.key !== 'Escape') return;
            e.stopPropagation(); // the first Escape closes only this list
            setMultiPicker(null);
          }}
        >
          <div className="mb-2 flex items-center justify-between border-b border-hairline pb-1.5">
            <span className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-champagne">
              <Layers className="h-3.5 w-3.5" />
              {multiPicker.items.length} Overlapping Metro Facilities
            </span>
            <button
              onClick={() => setMultiPicker(null)}
              aria-label="Close"
              autoFocus
              className="rounded p-0.5 text-muted hover:text-ivory"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="max-h-64 space-y-1.5 overflow-y-auto">
            {multiPicker.items.map((item) => {
              const bm = getBucketMeta(item.supply_bucket);
              return (
                <button
                  key={item.facility_id}
                  onClick={() => {
                    setSelectedFacilityId(item.facility_id);
                    setMultiPicker(null);
                  }}
                  className="w-full rounded-lg border border-hairline bg-obsidian p-2 text-left transition-colors hover:border-champagne hover:bg-elevated"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className={`rounded border px-1.5 py-0.5 text-[9px] font-semibold ${bm.bgClass}`}>
                      {bm.short}
                    </span>
                    <span className="font-mono text-[10px] font-medium text-champagne tabular-nums">
                      {item.min_clean_usd_hr != null
                        ? formatRate(item.min_clean_usd_hr)
                        : formatMw(item.energized_mw)}
                    </span>
                  </div>
                  <div className="mt-1 truncate text-xs font-semibold text-ivory">
                    {item.site_name}
                  </div>
                  <div className="truncate text-[10px] text-muted">
                    {item.provider_name} · {item.facility_id}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Compact Bottom-Left Legend — 6 clean solid dots only */}
      <div
        className={`pointer-events-auto absolute z-10 hidden sm:flex flex-wrap items-center gap-x-3.5 gap-y-1 rounded-xl border border-hairline bg-panel/95 px-3 py-2 text-[10px] text-muted shadow-panel backdrop-blur-md transition-all ${
          activeMatch && matchRailOpen
            ? `left-[412px] ${shortlistIds.length ? 'bottom-[72px]' : 'bottom-4'}`
            : 'bottom-4 left-3'
        }`}
      >
        {[
          'esds_native',
          'sovereign_ai_factory',
          'neocloud',
          'hyperscaler',
          'turnkey_oem',
          'colocation_shell',
        ].map((b) => (
          <span key={b} className="flex items-center gap-1.5">
            <span
              className="h-2.5 w-2.5 rounded-full ring-1 ring-white dark:ring-[#141311]"
              style={{
                backgroundColor:
                  theme === 'dark' ? BUCKET_META[b].darkColor : BUCKET_META[b].color,
              }}
            />
            <span className={b === 'esds_native' ? 'font-semibold text-green-700 dark:text-emerald-300' : 'text-ivory/85'}>
              {BUCKET_META[b].short}
            </span>
          </span>
        ))}
        {precisionRingGeoJSON.features.length > 0 && (
          <span className="flex items-center gap-1.5 border-l border-hairline pl-2.5 text-champagne">
            <span className="inline-block h-3 w-3 rounded-full border border-dashed border-champagne" />
            <span>±{precisionRingGeoJSON.features[0].properties.radius_km} km precision</span>
          </span>
        )}
      </div>
    </div>
  );
}
