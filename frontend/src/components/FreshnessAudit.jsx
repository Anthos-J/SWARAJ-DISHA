import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Ban,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleDashed,
  CircleX,
  ExternalLink,
  Lock,
  RefreshCw,
  Search,
  ServerCrash,
  WifiOff,
} from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';

const STALE_OPTIONS = [7, 14, 30, 60, 90];
const PAGE_SIZE = 50;

const BAND_LABELS = {
  '0-30': '0–30 days',
  '31-60': '31–60',
  '61-90': '61–90',
  'over-90': 'Over 90',
  undated: 'No date',
};

const RED = 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300';
const AMBER =
  'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200';
const SKY = 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200';
const NEUTRAL = 'border-hairline bg-obsidian text-muted';

const RESULT_META = {
  reachable: { label: 'Reachable', icon: CircleCheck, tone: SKY },
  restricted: { label: 'Restricted', icon: Lock, tone: AMBER },
  broken: { label: 'Broken', icon: CircleX, tone: RED },
  server_error: { label: 'Server error', icon: ServerCrash, tone: RED },
  unreachable: { label: 'Unreachable', icon: WifiOff, tone: RED },
  blocked: { label: 'Blocked by policy', icon: Ban, tone: NEUTRAL },
  unchecked: { label: 'Not checked', icon: CircleDashed, tone: NEUTRAL },
};

const ERROR_TEXT = {
  timeout: 'Timed out',
  dns_error: 'Address not found',
  certificate_error: 'Security certificate problem',
  tls_error: 'Secure connection failed',
  connection_error: 'Connection failed',
  bad_response: 'Unreadable reply',
  too_many_redirects: 'Too many redirects',
  address_not_public: 'Not a public address',
  port_not_allowed: 'Port not allowed',
  scheme_not_allowed: 'Not a web link',
  credentials_in_url: 'Link contains a login',
  invalid_url: 'Not a valid link',
  invalid_host: 'Not a valid link',
};

const ENTITY_LABELS = { price: 'Prices', site: 'Site', overlay: 'Partner overlay' };

const resultKey = (link) => link.result || 'unchecked';

const FILTERS = [
  ['all', 'All', () => true],
  ['attention', 'Needs attention', (l) => ['broken', 'server_error', 'unreachable', 'blocked'].includes(l.result)],
  ['restricted', 'Restricted', (l) => l.result === 'restricted'],
  ['reachable', 'Reachable', (l) => l.result === 'reachable'],
  ['unchecked', 'Not checked', (l) => !l.result],
];

export default function FreshnessAudit() {
  const { showToast } = useAtlas();
  const [staleDays, setStaleDays] = useState(30);
  const [report, setReport] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [probing, setProbing] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [openCategory, setOpenCategory] = useState(null);
  const [filter, setFilter] = useState('all');
  const [staleOnly, setStaleOnly] = useState(false);
  const [search, setSearch] = useState('');
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getFreshness(staleDays)
      .then((res) => {
        if (cancelled) return;
        setReport(res);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [staleDays, reloadKey]);

  useEffect(() => setVisibleCount(PAGE_SIZE), [filter, staleOnly, search]);

  const runProbe = useCallback(async () => {
    setProbing(true);
    try {
      const res = await api.probeFreshness();
      const ok = res.results.reachable;
      showToast(`Checked ${res.checked} links: ${ok} reachable, ${res.checked - ok} other`, 'success');
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setProbing(false);
      setReloadKey((k) => k + 1);
    }
  }, [showToast]);

  const links = report?.links;
  const shown = useMemo(() => {
    const test = FILTERS.find(([key]) => key === filter)[2];
    const q = search.trim().toLowerCase();
    return (links || []).filter(
      (l) =>
        test(l) &&
        (!staleOnly || l.is_stale) &&
        (!q || `${l.label} ${l.url} ${l.entity_id}`.toLowerCase().includes(q))
    );
  }, [links, filter, staleOnly, search]);

  if (!report) {
    return error ? (
      <div className={`rounded-xl border p-4 text-xs ${RED}`}>
        Could not load the freshness report: {error}
        <button onClick={() => setReloadKey((k) => k + 1)} className="ml-3 underline">
          Try again
        </button>
      </div>
    ) : (
      <div className="py-12 text-center text-xs text-muted">Loading freshness report...</div>
    );
  }

  const { coverage, categories, band_order: bands } = report;
  const pct = coverage.total ? Math.round((coverage.checked / coverage.total) * 100) : 0;

  return (
    <div className={`space-y-4 ${loading ? 'opacity-60' : ''}`}>
      {error && <div className={`rounded-lg border p-3 text-xs ${RED}`}>Could not refresh: {error}</div>}

      {/* Record ages */}
      <section className="rounded-xl border border-hairline bg-panel p-4" aria-label="Record ages">
        <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="font-display text-base font-semibold text-ivory">How old is our data?</h2>
            <p className="mt-0.5 text-[11px] text-muted">
              Days since each record was last checked at its source, as of {report.as_of}. Prices left out as outliers are
              not counted.
            </p>
          </div>
          <label className="flex items-center gap-2 text-[11px] text-muted">
            Stale after
            <select
              value={staleDays}
              onChange={(e) => setStaleDays(Number(e.target.value))}
              className="h-8 rounded-lg border border-hairline bg-obsidian px-2 text-xs text-ivory"
            >
              {STALE_OPTIONS.map((d) => (
                <option key={d} value={d}>
                  {d} days
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-xs">
            <thead className="border-b border-hairline text-[11px] text-muted">
              <tr>
                <th className="py-2 pr-3 text-left font-medium">Records</th>
                <th className="px-3 py-2 text-right font-medium">Total</th>
                {bands.map((b) => (
                  <th key={b} className="px-3 py-2 text-right font-medium">
                    {BAND_LABELS[b]}
                  </th>
                ))}
                <th className="px-3 py-2 text-right font-medium">Stale</th>
                <th className="py-2 pl-3 text-right font-medium">Oldest</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline/70 tabular-nums">
              {categories.map((cat) => {
                const open = openCategory === cat.key;
                return (
                  <React.Fragment key={cat.key}>
                    <AgeRow
                      row={cat}
                      bands={bands}
                      name={
                        cat.sources.length ? (
                          <button
                            onClick={() => setOpenCategory(open ? null : cat.key)}
                            aria-expanded={open}
                            className="inline-flex items-center gap-1 font-semibold text-ivory hover:text-champagne"
                          >
                            {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                            {cat.name}
                          </button>
                        ) : (
                          <span className="pl-[18px] font-semibold text-ivory">{cat.name}</span>
                        )
                      }
                    />
                    {open &&
                      cat.sources.map((s) => (
                        <AgeRow
                          key={s.name}
                          row={s}
                          bands={bands}
                          name={<span className="pl-[18px] text-muted">{s.name}</span>}
                        />
                      ))}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Source links */}
      <section className="rounded-xl border border-hairline bg-panel p-4 space-y-3" aria-label="Source links">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="font-display text-base font-semibold text-ivory">Do our source links still work?</h2>
            <p className="mt-0.5 max-w-2xl text-[11px] text-muted">
              A reachable page does not prove the price on it is still right. Checking a link never changes a price or a
              date. Intel-only sites are not checked.
            </p>
          </div>
          <button
            onClick={runProbe}
            disabled={probing || coverage.is_running || !coverage.total}
            className="inline-flex items-center gap-1.5 rounded-lg bg-ctaBg px-3.5 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${probing ? 'animate-spin' : ''}`} />
            {probing ? 'Checking links...' : 'Check next 15 links'}
          </button>
        </div>

        <div>
          <div className="flex flex-wrap justify-between gap-2 text-[11px] text-muted tabular-nums">
            <span>
              {coverage.checked} of {coverage.total} links checked
              {coverage.runs_left > 0 && ` · ${coverage.runs_left} more run${coverage.runs_left === 1 ? '' : 's'} to check them all`}
            </span>
            <span>
              {coverage.last_checked_at
                ? `Last check ${new Date(coverage.last_checked_at).toLocaleString()}`
                : 'No links checked yet'}
            </span>
          </div>
          <div
            className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-hairline"
            role="progressbar"
            aria-label="Links checked"
            aria-valuenow={pct}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="h-full rounded-full bg-champagne" style={{ width: `${pct}%` }} />
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-muted" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search provider, site or link..."
              aria-label="Search links"
              className="h-8 w-60 rounded-lg border border-hairline bg-obsidian pl-8 pr-2.5 text-xs text-ivory placeholder:text-muted/70"
            />
          </div>
          {FILTERS.map(([key, label, test]) => (
            <button
              key={key}
              onClick={() => setFilter(key)}
              aria-pressed={filter === key}
              className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium tabular-nums ${
                filter === key
                  ? 'border-champagne/50 bg-champagne/15 text-champagne'
                  : 'border-hairline bg-obsidian text-muted hover:text-ivory'
              }`}
            >
              {label} {report.links.filter(test).length}
            </button>
          ))}
          <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-ivory">
            <input
              type="checkbox"
              checked={staleOnly}
              onChange={(e) => setStaleOnly(e.target.checked)}
              className="accent-champagne"
            />
            Stale only
          </label>
        </div>

        {shown.length === 0 ? (
          <div className="rounded-lg border border-dashed border-hairline p-8 text-center text-xs text-muted">
            No links match these filters.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-hairline">
            <table className="w-full min-w-[820px] text-left text-xs">
              <thead className="border-b border-hairline bg-elevated text-[11px] text-muted">
                <tr>
                  <th className="px-3 py-2 font-medium">Used for</th>
                  <th className="px-3 py-2 font-medium">Link</th>
                  <th className="px-3 py-2 font-medium">Record age</th>
                  <th className="px-3 py-2 font-medium">Link status</th>
                  <th className="px-3 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline/70">
                {shown.slice(0, visibleCount).map((l) => (
                  <tr key={l.url} className="align-top hover:bg-elevated/40">
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-ivory">{l.label}</div>
                      <div className="text-[10px] text-muted">
                        {ENTITY_LABELS[l.entity_type]}
                        {l.records > 1 && ` · ${l.records} records`}
                      </div>
                    </td>
                    <td className="max-w-[320px] px-3 py-2.5">
                      <a
                        href={l.url}
                        target="_blank"
                        rel="noreferrer"
                        title={l.url}
                        className="inline-flex max-w-full items-center gap-1 text-champagne hover:underline"
                      >
                        <span className="truncate">{l.url.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, '')}</span>
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 tabular-nums">
                      <span className={l.is_stale ? 'font-semibold text-amber-800 dark:text-amber-200' : 'text-ivory'}>
                        {l.age_days == null ? 'No date' : `${l.age_days} day${l.age_days === 1 ? '' : 's'}`}
                        {l.is_stale && ' · Stale'}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <ResultPill link={l} />
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right">
                      <a
                        href={`/partner-claim?${new URLSearchParams(l.claim)}`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-block rounded-lg border border-hairline bg-obsidian px-2.5 py-1.5 text-[11px] font-medium text-ivory hover:border-champagne/60 hover:text-champagne"
                      >
                        Request Partner Update
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {shown.length > visibleCount && (
          <button
            onClick={() => setVisibleCount((n) => n + PAGE_SIZE)}
            className="w-full rounded-lg border border-hairline py-2 text-xs text-muted hover:text-ivory"
          >
            Show more ({shown.length - visibleCount} left)
          </button>
        )}
      </section>
    </div>
  );
}

function AgeRow({ row, bands, name }) {
  return (
    <tr>
      <td className="py-2 pr-3 text-left">{name}</td>
      <td className="px-3 py-2 text-right text-ivory">{row.total.toLocaleString()}</td>
      {bands.map((b) => (
        <td key={b} className={`px-3 py-2 text-right ${row.bands[b] ? 'text-ivory' : 'text-muted/60'}`}>
          {row.bands[b].toLocaleString()}
        </td>
      ))}
      <td
        className={`px-3 py-2 text-right ${
          row.stale ? 'font-semibold text-amber-800 dark:text-amber-200' : 'text-muted/60'
        }`}
      >
        {row.stale.toLocaleString()}
      </td>
      <td className="whitespace-nowrap py-2 pl-3 text-right text-muted">{row.oldest || '—'}</td>
    </tr>
  );
}

function ResultPill({ link }) {
  const { label, icon: Icon, tone } = RESULT_META[resultKey(link)];
  const detail = [link.http_code, ERROR_TEXT[link.error_class]].filter(Boolean).join(' · ');
  return (
    <div>
      <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] font-medium ${tone}`}>
        <Icon className="h-3 w-3" />
        {label}
      </span>
      {link.checked_at && (
        <div className="mt-0.5 text-[10px] text-muted tabular-nums">
          {detail && `${detail} · `}
          {new Date(link.checked_at).toLocaleDateString()}
        </div>
      )}
    </div>
  );
}
