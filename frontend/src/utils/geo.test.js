import { describe, expect, it } from 'vitest';
import {
  LATENCY_HUBS,
  LATENCY_RINGS,
  MAP_EDGE_LAT,
  buildLatencyRings,
  buildPrecisionRing,
  circleEdge,
  circlePolygon,
  estimateRttMs,
  haversineKm,
  latencyNote,
} from './geo';

const hub = (id) => LATENCY_HUBS.find((h) => h.id === id);
const part = (fc, name) => fc.features.filter((f) => f.properties.part === name);
const biggestStep = (points) =>
  Math.max(...points.slice(1).map((p, i) => Math.abs(p[0] - points[i][0])));

describe('distance and latency', () => {
  it('matches known great-circle distances', () => {
    const between = (a, b) => haversineKm(a.lat, a.lng, b.lat, b.lng);
    expect(between(hub('mumbai'), hub('delhi'))).toBeCloseTo(1148, -1);
    expect(between(hub('mumbai'), hub('singapore'))).toBeCloseTo(3907, -2);
    expect(between(hub('frankfurt'), hub('ashburn'))).toBeCloseTo(6533, -2);
    expect(haversineKm(0, 0, 0, 90)).toBeCloseTo(10007.6, 0);
    expect(haversineKm(10, 179.5, 10, -179.5)).toBeLessThan(110);
    expect(haversineKm(10, 20, 10, 20)).toBe(0);
    expect(haversineKm(0, 0, 0, 180)).toBeCloseTo(20015, 0);
  });

  it('keeps every ring radius inside its label', () => {
    expect(LATENCY_RINGS.map((r) => estimateRttMs(r.km))).toEqual([19, 46, 91]);
    LATENCY_RINGS.forEach((r) => expect(estimateRttMs(r.km)).toBeLessThan(r.ms));
    expect(estimateRttMs(0)).toBe(3);
  });

  it('writes the note, and flags approximate pins', () => {
    const site = { lat: 28.6139, lng: 77.209, coord_precision: 'exact_city' };
    expect(latencyNote(hub('mumbai'), site)).toBe('~18 ms est. from Mumbai');
    for (const coord_precision of ['capital_country_level', 'amcompute_region_centroid']) {
      expect(latencyNote(hub('mumbai'), { ...site, coord_precision })).toBe(
        '~18 ms est. from Mumbai (approximate location)'
      );
    }
  });

  it('says nothing without a hub or a position', () => {
    expect(latencyNote(null, { lat: 1, lng: 1 })).toBeNull();
    expect(latencyNote(hub('mumbai'), null)).toBeNull();
    expect(latencyNote(hub('mumbai'), { lat: null, lng: null })).toBeNull();
    expect(latencyNote(hub('mumbai'), { lat: 'x', lng: 1 })).toBeNull();
  });
});

describe('rings', () => {
  it('has seven hubs with unique ids', () => {
    expect(LATENCY_HUBS.map((h) => h.name)).toEqual([
      'Mumbai', 'Delhi NCR', 'Bengaluru', 'Singapore', 'Abu Dhabi', 'Frankfurt', 'Ashburn',
    ]);
    expect(new Set(LATENCY_HUBS.map((h) => h.id)).size).toBe(7);
  });

  it.each(LATENCY_HUBS)('$name: rings are closed, continuous and at the right distance', (h) => {
    const rings = buildLatencyRings(h);
    expect(rings.features).toHaveLength(9);
    part(rings, 'fill').forEach((f) => {
      const ring = f.geometry.coordinates[0];
      expect(ring[0]).toEqual(ring[ring.length - 1]);
      expect(ring.flat().every(Number.isFinite)).toBe(true);
    });
    part(rings, 'edge').forEach((f) => {
      const points = f.geometry.coordinates;
      expect(biggestStep(points)).toBeLessThan(30);
      points.forEach(([lng, lat]) =>
        expect(haversineKm(h.lat, h.lng, lat, lng)).toBeCloseTo(f.properties.km, 3)
      );
    });
    part(rings, 'label').forEach((f) => {
      const [lng, lat] = f.geometry.coordinates;
      expect(haversineKm(h.lat, h.lng, lat, lng)).toBeCloseTo(f.properties.km, 3);
    });
  });

  it.each(['frankfurt', 'ashburn'])('%s: the 100 ms ring is a band along the top edge', (id) => {
    const h = hub(id);
    const edge = circleEdge(h.lat, h.lng, 6500);
    expect(edge.poleLat).toBe(MAP_EDGE_LAT);
    expect(edge.points[0][0]).toBeCloseTo(h.lng + 180, 6);
    expect(edge.points.at(-1)[0]).toBeCloseTo(h.lng - 180, 6);
    // The edge moves one way only: no doubling back, so the band cannot cross itself
    edge.points.slice(1).forEach((p, i) => expect(p[0]).toBeLessThan(edge.points[i][0]));
    expect(circlePolygon(edge).slice(-3, -1).map((p) => p[1])).toEqual([MAP_EDGE_LAT, MAP_EDGE_LAT]);
    // The outline must not include the closing edge
    const outline = part(buildLatencyRings(h), 'edge')[2].geometry.coordinates;
    expect(outline).toHaveLength(edge.points.length);
  });

  it('only Frankfurt and Ashburn reach the pole, and only at 6,500 km', () => {
    const polar = LATENCY_HUBS.flatMap((h) =>
      LATENCY_RINGS.filter((r) => circleEdge(h.lat, h.lng, r.km).poleLat != null).map((r) => [h.id, r.ms])
    );
    expect(polar).toEqual([['frankfurt', 100], ['ashburn', 100]]);
  });

  it('handles the south pole and the 180° line the same way', () => {
    const south = circleEdge(-60, 10, 6500);
    expect(south.poleLat).toBe(-MAP_EDGE_LAT);
    south.points.slice(1).forEach((p, i) => expect(p[0]).toBeGreaterThan(south.points[i][0]));
    const pacific = circleEdge(0, 175, 3200);
    expect(biggestStep(pacific.points)).toBeLessThan(5);
    expect(Math.max(...pacific.points.map((p) => p[0]))).toBeGreaterThan(180);
  });

  it('draws nothing when latency is off', () => {
    expect(buildLatencyRings(null).features).toEqual([]);
  });
});

describe('precision ring', () => {
  it('keeps its earlier radii and only marks approximate pins', () => {
    const at = (coord_precision) => buildPrecisionRing({ lat: 20, lng: 75, coord_precision });
    expect(at('amcompute_region_centroid').features[0].properties.radius_km).toBe(120);
    expect(at('capital_country_level').features[0].properties.radius_km).toBe(45);
    expect(at('amcompute_region_centroid').features[0].geometry.coordinates[0]).toHaveLength(65);
    expect(at('exact_city').features).toEqual([]);
    expect(buildPrecisionRing(undefined).features).toEqual([]);
  });
});
