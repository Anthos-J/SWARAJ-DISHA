import React, { useEffect, useMemo, useState } from 'react';
import { ArrowUpDown, BadgeCheck, ExternalLink, MapPin, MapPinOff, Search } from 'lucide-react';
import { api } from '../api/client';
import { useAuth } from '../state/AuthContext';
import LoadError from './LoadError';
import useMarketSummary from '../utils/useMarketSummary';
import { BUCKET_META, formatDate, formatRate, getBucketMeta } from '../utils/formatters';

export default function PricingDirectory() {
  const { isOps } = useAuth();
  const [data, setData] = useState({ providers: [], meta: null });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [unmappedOnly, setUnmappedOnly] = useState(false);
  const [mappedOnly, setMappedOnly] = useState(false);
  const [bucket, setBucket] = useState('');
  const [search, setSearch] = useState('');
  const market = useMarketSummary();
  const [sortBy, setSortBy] = useState('default');
  const [sortDir, setSortDir] = useState('asc');

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    api
      .getProviders({
        unmapped_only: unmappedOnly ? 'true' : undefined,
        mapped_only: mappedOnly ? 'true' : undefined,
        bucket: bucket || undefined,
        search: search || undefined,
      })
      .then((res) => current && setData(res))
      .catch((err) => current && setError(err.message))
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [unmappedOnly, mappedOnly, bucket, search, attempt]);

  const sortedProviders = useMemo(() => {
    const list = [...(data.providers || [])];
    if (sortBy === 'default') return list;
    list.sort((a, b) => {
      let av = a[sortBy];
      let bv = b[sortBy];
      if (av === null || av === undefined) av = sortDir === 'asc' ? Number.POSITIVE_INFINITY : -1;
      if (bv === null || bv === undefined) bv = sortDir === 'asc' ? Number.POSITIVE_INFINITY : -1;
      if (typeof av === 'string') return sortDir === 'asc' ? av.localeCompare(bv) : bv.localeCompare(av);
      return sortDir === 'asc' ? av - bv : bv - av;
    });
    return list;
  }, [data.providers, sortBy, sortDir]);

  const handleSort = (key) => {
    if (sortBy === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'));
    else {
      setSortBy(key);
      setSortDir('asc');
    }
  };

  return (
    <div className="flex h-full flex-col overflow-hidden bg-obsidian p-4 lg:p-6">
      {/* Header */}
      <div className="mb-4 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ivory">
            Global Pricing Directory
          </h1>
          <p className="mt-1 text-xs text-muted">
            All <span className="font-mono text-ivory">{data.meta?.total_providers ?? 201}</span> canonical providers — explicitly exposing{' '}
            <span className="font-mono text-champagne">{data.meta?.total_unmapped ?? 91}</span> unmapped AmCompute clouds with zero fabricated map pins.
            All hourly rates strictly exclude{market ? ` ${market.flagged_prices}` : ''} outlier-flagged rows.
            {market && ` Data version ${market.number}, prices checked up to ${formatDate(market.prices_checked_to)}.`}
          </p>
        </div>

        {/* Mode Toggle Pills */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => {
              setUnmappedOnly(false);
              setMappedOnly(false);
            }}
            className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
              !unmappedOnly && !mappedOnly
                ? 'border-champagne/50 bg-champagne/15 text-champagne'
                : 'border-hairline bg-panel text-muted hover:text-ivory'
            }`}
          >
            All Providers ({data.meta?.total_providers ?? 201})
          </button>
          <button
            onClick={() => {
              setUnmappedOnly(true);
              setMappedOnly(false);
            }}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
              unmappedOnly
                ? 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/60 dark:bg-amber-500/20 dark:text-amber-300'
                : 'border-hairline bg-panel text-muted hover:text-ivory'
            }`}
          >
            <MapPinOff className="h-3.5 w-3.5" />
            <span>Unmapped Priced Clouds ({data.meta?.total_unmapped ?? 91})</span>
          </button>
          <button
            onClick={() => {
              setUnmappedOnly(false);
              setMappedOnly(true);
            }}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
              mappedOnly
                ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/50 dark:bg-emerald-500/15 dark:text-emerald-300'
                : 'border-hairline bg-panel text-muted hover:text-ivory'
            }`}
          >
            <MapPin className="h-3.5 w-3.5" />
            <span>Mapped ({data.meta?.total_mapped ?? 110})</span>
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[220px] max-w-md">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-muted" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search provider, country, GPU SKU..."
            aria-label="Search providers"
            maxLength={200}
            className="h-9 w-full rounded-lg border border-hairline bg-panel pl-9 pr-3 text-xs text-ivory placeholder:text-muted focus:border-champagne/60 focus:outline-none"
          />
        </div>
        <select
          value={bucket}
          onChange={(e) => setBucket(e.target.value)}
          aria-label="Filter by supply bucket"
          className="h-9 rounded-lg border border-hairline bg-panel px-3 text-xs text-ivory focus:border-champagne/60 focus:outline-none"
        >
          <option value="">All Supply Buckets</option>
          {Object.entries(BUCKET_META).map(([k, v]) => (
            <option key={k} value={k}>
              {v.label}
            </option>
          ))}
        </select>
        <div className="ml-auto font-mono text-xs text-muted tabular-nums">
          {error ? 'Not loaded' : `Showing ${sortedProviders.length} providers`}
        </div>
      </div>

      {/* Table */}
      <div className="flex-1 overflow-auto rounded-xl border border-hairline bg-panel">
        <table className="w-full min-w-[960px] text-left text-xs">
          <thead className="sticky top-0 z-10 border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
            <tr>
              <Th label="Provider" dir={sortBy === 'provider_name' ? sortDir : null} onClick={() => handleSort('provider_name')} />
              <Th label="Supply Bucket" dir={sortBy === 'supply_bucket' ? sortDir : null} onClick={() => handleSort('supply_bucket')} />
              <th className="px-3 py-2.5 font-semibold">Map Status</th>
              <th className="px-3 py-2.5 font-semibold">HQ / Footprint</th>
              <Th label="Clean Rows" dir={sortBy === 'clean_offering_count' ? sortDir : null} onClick={() => handleSort('clean_offering_count')} />
              <Th label="Min Clean" dir={sortBy === 'min_clean_usd_hr' ? sortDir : null} onClick={() => handleSort('min_clean_usd_hr')} />
              <Th label="Min H100" dir={sortBy === 'min_h100_usd_hr' ? sortDir : null} onClick={() => handleSort('min_h100_usd_hr')} />
              <Th label="Min Blackwell" dir={sortBy === 'min_blackwell_usd_hr' ? sortDir : null} onClick={() => handleSort('min_blackwell_usd_hr')} />
              <th className="px-3 py-2.5 font-semibold">Clean Priced GPUs</th>
              <th className="px-3 py-2.5 font-semibold">Actions / URL</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/70">
            {loading && (
              <tr>
                <td colSpan={10} className="py-12 text-center text-muted">
                  Loading provider pricing directory...
                </td>
              </tr>
            )}
            {!loading && error && (
              <tr>
                <td colSpan={10} className="py-12 text-center">
                  <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />
                </td>
              </tr>
            )}
            {!loading &&
              !error &&
              sortedProviders.map((p) => {
                const bm = getBucketMeta(p.supply_bucket);
                const gpus = (p.clean_gpu_list || p.priced_gpus || '')
                  .split(/[;,]/)
                  .map((s) => s.trim())
                  .filter(Boolean);
                return (
                  <tr
                    key={p.provider_id}
                    className={`hover:bg-elevated/60 transition-colors ${
                      p.provider_id === 'PRV_ESDS' ? 'bg-emerald-500/5' : ''
                    }`}
                  >
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-ivory">{p.provider_name}</span>
                        {p.has_live_verified_capacity && (
                          <span className="inline-flex items-center gap-0.5 rounded border border-emerald-300 bg-emerald-50 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300">
                            <BadgeCheck className="h-2.5 w-2.5" /> Verified Live
                          </span>
                        )}
                      </div>
                      <div className="font-mono text-[10px] text-muted">{p.provider_id}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] font-medium ${bm.bgClass}`}>
                        <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: bm.color }} />
                        {bm.label}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      {p.has_map_pin ? (
                        <span className="inline-flex items-center gap-1 rounded border border-emerald-300 bg-emerald-50 px-2 py-0.5 text-[10px] text-emerald-800 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300">
                          <MapPin className="h-3 w-3" /> Mapped
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-[10px] text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
                          <MapPinOff className="h-3 w-3" /> No Pin Yet
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-muted max-w-[200px] truncate" title={p.hq_display}>
                      {p.hq_display || 'Undisclosed'}
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                      {p.verified_clean_count > 0 ? p.verified_clean_count : <span className="text-muted">—</span>}
                      {p.flagged_outlier_count > 0 && (
                        <span
                          className="ml-1 text-[10px] text-amber-700 dark:text-amber-400"
                          title={`${p.flagged_outlier_count} outlier-flagged rows excluded`}
                        >
                          ({p.flagged_outlier_count} excl.)
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-champagne">
                      <span className="inline-flex items-center gap-1.5">
                        {formatRate(p.min_clean_usd_hr)}
                        {p.min_clean_usd_hr != null && p.min_clean_is_spot && <SpotBadge />}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-ivory">
                      {p.min_h100_usd_hr != null ? formatRate(p.min_h100_usd_hr) : '—'}
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums text-emerald-700 dark:text-emerald-300">
                      {p.min_blackwell_usd_hr != null ? (
                        <span className="inline-flex items-center gap-1.5">
                          {formatRate(p.min_blackwell_usd_hr)}
                          {p.min_blackwell_is_spot && <SpotBadge />}
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap gap-1 max-w-[240px]">
                        {gpus.slice(0, 5).map((g) => (
                          <span
                            key={g}
                            className="rounded border border-hairline bg-obsidian px-1.5 py-0.5 font-mono text-[10px] text-muted"
                          >
                            {g}
                          </span>
                        ))}
                        {gpus.length > 5 && (
                          <span className="font-mono text-[10px] text-muted">+{gpus.length - 5}</span>
                        )}
                        {gpus.length === 0 && <span className="text-[10px] text-muted">Enterprise Quote</span>}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        {isOps && !p.has_map_pin && p.supply_bucket !== 'captive_intel' && (
                          <a
                            href={`/partner-claim?provider_id=${encodeURIComponent(p.provider_id)}`}
                            target="_blank"
                            rel="noreferrer"
                            className="whitespace-nowrap rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-900 hover:bg-amber-100 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300"
                          >
                            Map / Claim
                          </a>
                        )}
                        {p.primary_url ? (
                          <a
                            href={p.primary_url}
                            target="_blank"
                            rel="noreferrer"
                            aria-label={`Open ${p.provider_name} website`}
                            className="text-champagne hover:underline"
                          >
                            <ExternalLink className="h-3.5 w-3.5" />
                          </a>
                        ) : (
                          !p.has_map_pin && p.supply_bucket !== 'captive_intel' ? null : <span className="text-muted">—</span>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function SpotBadge() {
  return (
    <span
      title="Spot / preemptible rate — confirm dedicated reserved pricing via RFQ"
      className="rounded border border-amber-300 bg-amber-50 px-1 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-wide text-amber-800 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300"
    >
      SPOT
    </span>
  );
}

function Th({ label, dir, onClick }) {
  return (
    <th aria-sort={dir ? `${dir}ending` : undefined} className="px-3 py-2.5 font-semibold">
      <button
        type="button"
        onClick={onClick}
        className="inline-flex items-center gap-1 uppercase tracking-wider transition-colors hover:text-champagne"
      >
        {label}
        <ArrowUpDown className="h-3 w-3 opacity-60" />
      </button>
    </th>
  );
}
