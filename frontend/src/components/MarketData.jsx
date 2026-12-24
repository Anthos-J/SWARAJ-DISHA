import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, ExternalLink } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { formatDate } from '../utils/formatters';
import Dialog from './Dialog';
import LoadError from './LoadError';

const PRIMARY = 'rounded-lg bg-ctaBg px-3 py-1.5 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50';
const PLAIN = 'rounded-lg border border-hairline px-2.5 py-1 text-xs font-medium text-ivory hover:border-champagne disabled:opacity-50';
const CARD = 'rounded-xl border border-hairline bg-panel p-4';
const AMBER = 'text-amber-800 dark:text-amber-300';
const FIELD = 'rounded-lg border border-hairline bg-obsidian px-2 py-1 text-xs text-ivory focus:border-champagne/60 focus:outline-none';
const TH = 'px-3 py-2 text-left text-[10px] font-semibold uppercase tracking-wider text-muted';
const TD = 'px-3 py-2.5 align-top';
const EVERY = [
  [1, 'Every day'],
  [7, 'Every week'],
  [30, 'Every 30 days'],
];
const TABS = [
  ['pending', 'To check'],
  ['approved', 'Approved'],
  ['rejected', 'Rejected'],
];

const usd = (v) => (v === null || v === undefined ? '—' : `$${v.toFixed(2)}`);
const mw = (v) => (v === null || v === undefined ? 'Undisclosed' : `${v.toLocaleString('en-IN')} MW`);
const count = (n, one, many = `${one}s`) => `${n.toLocaleString('en-IN')} ${n === 1 ? one : many}`;

function describe({ kind, summary: s }) {
  if (kind === 'recheck') return `${s.count} unchanged. Only their check date moves.`;
  if (kind === 'news') return `News from ${formatDate(s.published)}`;
  const parts = [
    [s.changed, 'changed'],
    [s.added, 'added'],
    [s.removed, 'removed'],
  ].filter(([n]) => n > 0);
  const text = parts.map(([n, word]) => `${n} ${word}`).join(', ') || 'Current figures changed';
  if (kind === 'prices') return `Prices: ${text}. Lowest ${usd(s.lowest_before)} → ${usd(s.lowest_after)}`;
  return `Dates: ${text}. In use ${mw(s.before.energized_mw)} → ${mw(s.after.energized_mw)}`;
}

export default function MarketData() {
  const { showToast, refreshMap } = useAtlas();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState('pending');
  const [busy, setBusy] = useState(null);
  const [dialog, setDialog] = useState(null); // { type: 'terms' | 'change' | 'publish' | 'version', item }
  const request = useRef(0);

  const load = useCallback(() => {
    const mine = ++request.current;
    return api
      .getMarketData()
      .then((res) => {
        if (mine !== request.current) return;
        setData(res);
        setError(null);
      })
      .catch((err) => mine === request.current && setError(err.message));
  }, []);
  useEffect(() => {
    load();
    return () => {
      request.current += 1;
    };
  }, [load]);

  // One step at a time: the server refuses overlapping work anyway
  const run = async (name, step, done) => {
    setBusy(name);
    try {
      const res = await step();
      const [message, tone] = [].concat(done(res));
      showToast(message, tone || 'success');
      setDialog(null);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      await load();
      setBusy(null);
    }
  };

  if (error && !data) return <LoadError message={error} onRetry={load} />;
  if (!data) return <div role="status" className="py-12 text-center text-xs text-muted">Loading market data...</div>;

  const byStatus = (status) => data.changes.filter((c) => c.status === status);
  const shown = byStatus(tab);
  const approved = byStatus('approved');
  const safe = byStatus('pending').filter((c) => c.warnings.length === 0);
  const active = data.versions.find((v) => v.is_active);

  const decide = (changes, decision) =>
    run(
      'decide',
      () => api.decideMarketChanges(changes.map((c) => c.change_id), decision),
      (res) => `${count(res.changes, 'change')} ${decision === 'pending' ? 'put back' : decision}`
    );
  const setSource = (s, settings) =>
    run('source', () => api.setMarketSource(s.source_id, { is_on: s.is_on, every_days: s.every_days, ...settings }), () => `${s.name} saved`);
  const collect = (s) =>
    run(s.source_id, () => api.collectMarketSource(s.source_id), (res) =>
      res.problem ? [res.problem, 'warn'] : res.changes ? `${count(res.changes, 'change')} to check` : 'Nothing new to check'
    );
  const switched = (message) => {
    refreshMap();
    return message;
  };

  return (
    <div className="space-y-4 pb-8 text-xs">
      <p className="text-muted">
        New prices, site power and news are collected here. Nothing changes in the app until you approve and publish it.{' '}
        <strong className="text-ivory">
          Version {active.number} is in use{active.created_at ? `, published ${formatDate(active.created_at)}` : ' (the original data)'}.
        </strong>
      </p>
      {data.problem && (
        <p role="alert" className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
          <AlertTriangle className="h-4 w-4 shrink-0" /> {data.problem}
        </p>
      )}
      {error && <p role="alert" className="text-red-700 dark:text-red-300">Could not refresh: {error}</p>}

      <section aria-labelledby="market-sources">
        <h2 id="market-sources" className="mb-2 font-display text-sm font-semibold text-ivory">1. Sources</h2>
        <ul className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          {data.sources.map((s) => (
            <li key={s.source_id} className={`${CARD} flex flex-col gap-2`}>
              <div className="flex items-start justify-between gap-2">
                <h3 className="font-semibold text-ivory">{s.name}</h3>
                <span className={`shrink-0 rounded border px-1.5 text-[10px] font-semibold ${s.is_on ? 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200' : 'border-hairline text-muted'}`}>
                  {s.is_on ? 'On' : 'Off'}
                </span>
              </div>
              <p className="text-muted">
                {s.licence} ·{' '}
                <a href={s.terms_url} target="_blank" rel="noreferrer" className="text-champagne hover:underline">
                  Terms <ExternalLink className="inline h-3 w-3" />
                </a>
              </p>
              <LastRun run={s.last_run} />
              <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
                {s.is_on ? (
                  <>
                    <button type="button" className={PRIMARY} disabled={busy !== null} onClick={() => collect(s)}>
                      {busy === s.source_id ? 'Collecting...' : 'Collect now'}
                    </button>
                    <select
                      aria-label={`How often to collect ${s.name}`}
                      className={FIELD}
                      value={s.every_days}
                      disabled={busy !== null}
                      onChange={(e) => setSource(s, { every_days: Number(e.target.value) })}
                    >
                      {EVERY.map(([days, label]) => (
                        <option key={days} value={days}>{label}</option>
                      ))}
                    </select>
                    <button type="button" className={PLAIN} disabled={busy !== null} onClick={() => setSource(s, { is_on: false })}>
                      Turn off
                    </button>
                  </>
                ) : (
                  <button type="button" className={PRIMARY} disabled={busy !== null} onClick={() => setDialog({ type: 'terms', item: s })}>
                    Turn on
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="market-changes" className={CARD}>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <h2 id="market-changes" className="font-display text-sm font-semibold text-ivory">2. Changes</h2>
          <div className="flex flex-wrap gap-2">
            {tab === 'pending' && safe.length > 0 && (
              <button type="button" className={PLAIN} disabled={busy !== null} onClick={() => decide(safe, 'approved')}>
                Approve {safe.length} without warnings
              </button>
            )}
            <button type="button" className={PRIMARY} disabled={busy !== null || !approved.length} onClick={() => setDialog({ type: 'publish' })}>
              Publish {approved.length} approved
            </button>
          </div>
        </div>
        <div className="mb-2 flex flex-wrap gap-1.5">
          {TABS.map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-pressed={tab === id}
              onClick={() => setTab(id)}
              className={`rounded-lg border px-2.5 py-1 font-medium ${tab === id ? 'border-champagne/50 bg-champagne/15 text-champagne' : 'border-hairline text-muted hover:text-ivory'}`}
            >
              {label} ({byStatus(id).length})
            </button>
          ))}
        </div>
        {shown.length === 0 ? (
          <p className="py-6 text-center text-muted">
            {tab === 'pending' ? 'Nothing to check. Turn on a source and select Collect now.' : 'None.'}
          </p>
        ) : (
          <ul className="divide-y divide-hairline border-t border-hairline sm:max-h-[32rem] sm:overflow-y-auto">
            {shown.map((c) => (
              <li key={c.change_id} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2 py-2.5 pr-2">
                <div className="min-w-0 flex-1 basis-64">
                  <p className="font-medium text-ivory">{c.target_name}</p>
                  <p className="text-muted">{describe(c)}</p>
                  {c.warnings.map((w) => (
                    <p key={w} className={`mt-0.5 flex items-start gap-1 ${AMBER}`}>
                      <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" /> {w}
                    </p>
                  ))}
                  {c.decided_by && <p className="mt-0.5 text-[10px] text-muted">By {c.decided_by}</p>}
                </div>
                <div className="flex shrink-0 gap-1.5">
                  <button type="button" className={PLAIN} aria-label={`Details of ${c.target_name}`} onClick={() => setDialog({ type: 'change', item: c })}>
                    Details
                  </button>
                  {tab === 'pending' ? (
                    <>
                      <button type="button" className={PLAIN} aria-label={`Reject ${c.target_name}`} disabled={busy !== null} onClick={() => decide([c], 'rejected')}>
                        Reject
                      </button>
                      <button type="button" className={PLAIN} aria-label={`Approve ${c.target_name}`} disabled={busy !== null} onClick={() => decide([c], 'approved')}>
                        Approve
                      </button>
                    </>
                  ) : (
                    <button type="button" className={PLAIN} aria-label={`Put back ${c.target_name}`} disabled={busy !== null} onClick={() => decide([c], 'pending')}>
                      Put back
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="market-versions" className={CARD}>
        <h2 id="market-versions" className="mb-2 font-display text-sm font-semibold text-ivory">3. Versions</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px]">
            <thead className="border-b border-hairline">
              <tr>
                {['Version', 'Published', 'Prices used', 'Pricing model score', 'File hash', ''].map((h, i) => (
                  <th key={h || i} scope="col" className={TH}>{h || <span className="sr-only">Action</span>}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {data.versions.map((v) => (
                <tr key={v.version_id}>
                  <td className={`${TD} font-semibold text-ivory`}>{v.number}</td>
                  <td className={`${TD} text-muted`}>
                    {v.created_at ? `${formatDate(v.created_at)} by ${v.created_by}, ${count(v.changes, 'change')}` : 'Original data'}
                  </td>
                  <td className={`${TD} font-mono text-ivory`}>{v.clean_prices?.toLocaleString('en-IN') ?? '—'}</td>
                  <td className={`${TD} font-mono text-ivory`}>{v.model_score ?? '—'}</td>
                  <td className={`${TD} font-mono text-muted`} title={v.sha256}>{v.sha256.slice(0, 12)}</td>
                  <td className={`${TD} text-right`}>
                    {v.is_active ? (
                      <span className="inline-flex items-center gap-1 font-medium text-ivory">
                        <CheckCircle2 className="h-3.5 w-3.5 text-champagne" /> In use
                      </span>
                    ) : (
                      <button type="button" className={PLAIN} disabled={busy !== null} onClick={() => setDialog({ type: 'version', item: v })}>
                        Use version {v.number}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {dialog?.type === 'terms' && (
        <TermsDialog
          source={dialog.item}
          busy={busy !== null}
          onClose={() => setDialog(null)}
          onConfirm={(every_days) => setSource(dialog.item, { is_on: true, terms_confirmed: true, every_days })}
        />
      )}
      {dialog?.type === 'change' && <ChangeDialog change={dialog.item} onClose={() => setDialog(null)} />}
      {dialog?.type === 'publish' && (
        <ConfirmDialog
          title={`Publish ${count(approved.length, 'change')}?`}
          text="This makes a new version and everyone starts using it. The current version is kept, so you can go back. If the pricing model becomes too inaccurate, nothing is published."
          action={busy ? 'Publishing...' : 'Publish'}
          busy={busy !== null}
          onClose={() => setDialog(null)}
          onConfirm={() => run('publish', api.publishMarketData, (res) => switched(`Version ${res.number} is in use`))}
        />
      )}
      {dialog?.type === 'version' && (
        <ConfirmDialog
          title={`Use version ${dialog.item.number}?`}
          text="Everyone starts using this version. No version is deleted. Changes that are waiting are cleared, so collect again afterwards."
          action="Use this version"
          busy={busy !== null}
          onClose={() => setDialog(null)}
          onConfirm={() =>
            run('version', () => api.useMarketVersion(dialog.item.version_id), () => switched(`Version ${dialog.item.number} is in use`))
          }
        />
      )}
    </div>
  );
}

function LastRun({ run }) {
  if (!run) return <p className="text-muted">Not collected yet.</p>;
  return (
    <div className="space-y-1 text-muted">
      <p>
        Collected {formatDate(run.finished_at)}
        {run.source_date && `, source dated ${formatDate(run.source_date)}`}
      </p>
      {run.problem && <p className={AMBER}>{run.problem}</p>}
      {run.skipped.map((s) => (
        <details key={s.why}>
          <summary className="cursor-pointer hover:text-ivory">
            Left out: {s.why} ({s.names.length})
          </summary>
          <p className="mt-1 max-h-32 overflow-y-auto">{s.names.join(', ')}</p>
        </details>
      ))}
    </div>
  );
}

function TermsDialog({ source, busy, onClose, onConfirm }) {
  const [read, setRead] = useState(false);
  const [days, setDays] = useState(source.every_days);
  return (
    <Dialog labelledBy="terms-title" onClose={onClose} className="max-w-md">
      <div className="space-y-4 p-5 text-xs">
        <h2 id="terms-title" className="font-display text-base font-semibold text-ivory">Turn on {source.name}</h2>
        <p className="text-muted">
          Licence: {source.licence}.{' '}
          <a href={source.terms_url} target="_blank" rel="noreferrer" className="text-champagne hover:underline">
            Read the terms <ExternalLink className="inline h-3 w-3" />
          </a>
        </p>
        <label className="flex items-start gap-2 text-ivory">
          <input type="checkbox" className="mt-0.5" checked={read} onChange={(e) => setRead(e.target.checked)} />
          I have read the terms, and ESDS may use this data. My name is recorded.
        </label>
        <label className="block space-y-1 text-muted">
          <span className="block">Collect</span>
          <select className={FIELD} value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {EVERY.map(([d, label]) => (
              <option key={d} value={d}>{label}</option>
            ))}
          </select>
        </label>
        <div className="flex justify-end gap-2">
          <button type="button" className={PLAIN} onClick={onClose}>Cancel</button>
          <button type="button" className={PRIMARY} disabled={!read || busy} onClick={() => onConfirm(days)}>Turn on</button>
        </div>
      </div>
    </Dialog>
  );
}

function ConfirmDialog({ title, text, action, busy, onClose, onConfirm }) {
  return (
    <Dialog labelledBy="confirm-title" onClose={onClose} className="max-w-md">
      <div className="space-y-4 p-5 text-xs">
        <h2 id="confirm-title" className="font-display text-base font-semibold text-ivory">{title}</h2>
        <p className="text-muted">{text}</p>
        <div className="flex justify-end gap-2">
          <button type="button" className={PLAIN} onClick={onClose}>Cancel</button>
          <button type="button" className={PRIMARY} disabled={busy} onClick={onConfirm}>{action}</button>
        </div>
      </div>
    </Dialog>
  );
}

function ChangeDialog({ change, onClose }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let current = true;
    setError(null);
    api
      .getMarketChange(change.change_id)
      .then((res) => current && setDetail(res))
      .catch((err) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [change.change_id, attempt]);

  return (
    <Dialog labelledBy="change-title" onClose={onClose} className="max-w-4xl">
      <div className="flex max-h-[85vh] flex-col gap-3 p-5 text-xs">
        <h2 id="change-title" className="font-display text-base font-semibold text-ivory">{change.target_name}</h2>
        <p className="text-muted">{describe(change)}</p>
        <div className="min-h-0 flex-1 overflow-auto">
          {error ? (
            <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />
          ) : !detail ? (
            <p role="status" className="text-muted">Loading...</p>
          ) : detail.url ? (
            <a href={detail.url} target="_blank" rel="noreferrer" className="text-champagne hover:underline">{detail.url}</a>
          ) : detail.names.length > 0 ? (
            <p className="text-ivory">{detail.names.join(', ')}</p>
          ) : change.kind === 'prices' ? (
            <PriceLines lines={detail.lines} />
          ) : (
            <TimelineLines lines={detail.lines} />
          )}
        </div>
        <div className="flex justify-end">
          <button type="button" className={PLAIN} onClick={onClose}>Close</button>
        </div>
      </div>
    </Dialog>
  );
}

const WHAT = { added: 'Added', removed: 'Removed', changed: 'Changed' };

function PriceLines({ lines }) {
  return (
    <table className="w-full min-w-[680px]">
      <thead className="border-b border-hairline">
        <tr>
          {['', 'GPU', 'Term', 'Region', 'Old', 'New', 'Source'].map((h, i) => (
            <th key={h || i} scope="col" className={TH}>{h || 'What'}</th>
          ))}
        </tr>
      </thead>
      <tbody className="divide-y divide-hairline">
        {lines.map((l, i) => (
          <tr key={i}>
            <td className={`${TD} text-muted`}>{WHAT[l.what]}</td>
            <td className={`${TD} text-ivory`}>
              {l.gpu}
              {l.as_listed !== l.gpu && <span className="block text-muted">{l.as_listed}</span>}
              {l.flag && <span className={`block ${AMBER}`}>Not used in prices: {l.flag}</span>}
            </td>
            <td className={`${TD} text-muted`}>{l.term}</td>
            <td className={`${TD} text-muted`}>{l.region || '—'}</td>
            <td className={`${TD} font-mono text-muted`}>{usd(l.before)}</td>
            <td className={`${TD} font-mono text-ivory`}>{usd(l.after)}</td>
            <td className={TD}>
              <a href={l.url} target="_blank" rel="noreferrer" aria-label="Open the source page" className="text-champagne">
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function TimelineLines({ lines }) {
  if (!lines.length) return <p className="text-muted">The dates are the same. An expected date has passed, so the current figures move.</p>;
  return (
    <ul className="divide-y divide-hairline">
      {lines.map((l) => (
        <li key={l.date} className="space-y-1 py-2.5">
          <p className="font-medium text-ivory">
            {formatDate(l.date)} · {WHAT[l.what]} · {mw(l.before)} → {mw(l.after)}
          </p>
          <p className="whitespace-pre-line break-words text-muted">{l.text}</p>
        </li>
      ))}
    </ul>
  );
}
