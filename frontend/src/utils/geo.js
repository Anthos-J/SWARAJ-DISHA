/** Distance, latency and circle geometry for the War Room map. */

const EARTH_RADIUS_KM = 6371.0088;
const RAD = Math.PI / 180;
// Web Mercator stops here, so this latitude is the map's top (and bottom) edge.
export const MAP_EDGE_LAT = 85.0511;

export const LATENCY_HUBS = [
  { id: 'mumbai', name: 'Mumbai', lat: 19.076, lng: 72.8777 },
  { id: 'delhi', name: 'Delhi NCR', lat: 28.6139, lng: 77.209 },
  { id: 'bengaluru', name: 'Bengaluru', lat: 12.9716, lng: 77.5946 },
  { id: 'singapore', name: 'Singapore', lat: 1.3521, lng: 103.8198 },
  { id: 'abu_dhabi', name: 'Abu Dhabi', lat: 24.4539, lng: 54.3773 },
  { id: 'frankfurt', name: 'Frankfurt', lat: 50.1109, lng: 8.6821 },
  { id: 'ashburn', name: 'Ashburn', lat: 39.0438, lng: -77.4874 },
];

// One ink colour for all rings (green is reserved for ESDS); the dash pattern tells them apart.
export const LATENCY_RINGS = [
  { ms: 20, km: 1200, dash: null },
  { ms: 50, km: 3200, dash: [6, 3] },
  { ms: 100, km: 6500, dash: [1.5, 2.5] },
];

// Pins placed at a country or region centre, so any distance from them is rough.
const APPROXIMATE_PRECISION = new Set(['capital_country_level', 'amcompute_region_centroid']);

const collection = (features) => ({ type: 'FeatureCollection', features });
const feature = (type, coordinates, properties) => ({
  type: 'Feature',
  geometry: { type, coordinates },
  properties,
});

export function haversineKm(lat1, lng1, lat2, lng2) {
  const dLat = (lat2 - lat1) * RAD;
  const dLng = (lng2 - lng1) * RAD;
  const h =
    Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(dLng / 2) ** 2;
  return 2 * EARTH_RADIUS_KM * Math.asin(Math.min(1, Math.sqrt(h)));
}

/** Rough fibre round trip: 35% longer than the direct path, 100 km per ms, plus 3 ms of equipment. */
export function estimateRttMs(km) {
  return Math.round((km * 1.35) / 100 + 3);
}

/** "~46 ms est. from Mumbai", or null when no hub is chosen or the site has no position. */
export function latencyNote(hub, site) {
  if (!hub || !site || site.lat == null || site.lng == null) return null;
  const lat = Number(site.lat);
  const lng = Number(site.lng);
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  const note = `~${estimateRttMs(haversineKm(hub.lat, hub.lng, lat, lng))} ms est. from ${hub.name}`;
  return APPROXIMATE_PRECISION.has(site.coord_precision) ? `${note} (approximate location)` : note;
}

/**
 * Edge of a circle on the globe, as [lng, lat] points with no 360° jumps. Longitudes may pass
 * ±180, which the map draws correctly. If the circle covers a pole, the edge does not close: it
 * runs once round the globe, from centre +180° to centre -180°.
 */
export function circleEdge(lat, lng, radiusKm, steps = 360) {
  const dist = radiusKm / EARTH_RADIUS_KM;
  const lat1 = lat * RAD;
  const coversNorth = lat + dist / RAD > 90;
  const coversSouth = lat - dist / RAD < -90;
  // Start on the far side of the pole, so the sweep never crosses the ±180° seam midway.
  const startBearing = coversSouth ? Math.PI : 0;
  const points = [];
  for (let i = 0; i <= steps; i++) {
    const bearing = startBearing + (i / steps) * 2 * Math.PI;
    const lat2 = Math.asin(
      Math.sin(lat1) * Math.cos(dist) + Math.cos(lat1) * Math.sin(dist) * Math.cos(bearing)
    );
    let offset =
      Math.atan2(
        Math.sin(bearing) * Math.sin(dist) * Math.cos(lat1),
        Math.cos(dist) - Math.sin(lat1) * Math.sin(lat2)
      ) / RAD;
    if (coversNorth || coversSouth) {
      // Rounding decides the sign of ±180 at the two ends, so set them explicitly.
      if (i === 0) offset = coversNorth ? 180 : -180;
      if (i === steps) offset = coversNorth ? -180 : 180;
    }
    points.push([lng + offset, lat2 / RAD]);
  }
  if (!coversNorth && !coversSouth) points[steps] = [...points[0]];
  return { points, poleLat: coversNorth ? MAP_EDGE_LAT : coversSouth ? -MAP_EDGE_LAT : null };
}

/** Closed ring for a fill. A circle covering a pole becomes a band closed along the map's edge. */
export function circlePolygon({ points, poleLat }) {
  if (poleLat == null) return points;
  const first = points[0];
  const last = points[points.length - 1];
  return [...points, [last[0], poleLat], [first[0], poleLat], [...first]];
}

/** Fill, outline and label features for the three latency rings around a hub. */
export function buildLatencyRings(hub) {
  if (!hub) return collection([]);
  return collection(
    LATENCY_RINGS.flatMap(({ ms, km }) => {
      const edge = circleEdge(hub.lat, hub.lng, km);
      const props = { ms, km };
      return [
        feature('Polygon', [circlePolygon(edge)], { ...props, part: 'fill' }),
        // Drawn separately so the band's closing edge along the map's top is never outlined.
        feature('LineString', edge.points, { ...props, part: 'edge' }),
        // South-east of the hub, clear of the filter bar and the footer
        feature('Point', edge.points[Math.round(edge.points.length * 0.375)], { ...props, part: 'label', label: `${ms} ms` }),
      ];
    })
  );
}

/** Uncertainty ring for a pin that marks a region or country centre. */
export function buildPrecisionRing(site) {
  const radiusKm = { amcompute_region_centroid: 120, capital_country_level: 45 }[site?.coord_precision];
  const lat = Number(site?.lat);
  const lng = Number(site?.lng);
  if (!radiusKm || Number.isNaN(lat) || Number.isNaN(lng)) return collection([]);
  const ring = circlePolygon(circleEdge(lat, lng, radiusKm, 64));
  return collection([
    feature('Polygon', [ring], { coord_precision: site.coord_precision, radius_km: radiusKm }),
  ]);
}
