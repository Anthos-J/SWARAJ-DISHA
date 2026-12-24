import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Gauge } from 'lucide-react';
import { api } from '../api/client';
import { formatDate } from '../utils/formatters';
import LoadError from './LoadError';
import SampleTag from './SampleTag';

const field = 'h-8 w-full rounded border border-hairline bg-panel px-2 text-xs text-ivory';
const PLAIN = 'rounded-md border border-hairline px-2.5 py-1 text-[11px] font-medium text-ivory hover:border-champagne disabled:opacity-50';
const PRIMARY = 'rounded-md bg-ctaBg px-3 py-1.5 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50';
const EMPTY = { nccl_busbw_gbps: '', tokens_per_sec: '', storage_read_gbps: '', thermal_throttle_detected: false, verified_by: '' };
const FIGURES = [
  ['nccl_busbw_gbps', 'GPU network', 'GB/s'],
  ['tokens_per_sec', 'Tokens', '/s'],
  ['storage_read_gbps', 'Storage read', 'GB/s'],
];

// Pilot results of one RFQ. Connected clusters are measured; the rest can still be typed in.
export default function PilotResults({ rfqDetail, onChanged, showToast }) {
  const rfqId = rfqDetail.rfq_id;
  const [data, setData] = useState(null); // { clusters, pilots, gpu_label }
  const [error, setError] = useState(null);
  const [chosen, setChosen] = useState('');
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ ...EMPTY, provider_id: rfqDetail.dispatches[0]?.provider_id });
  const request = useRef(0);

  const load = useCallback(() => {
    const mine = ++request.current;
    setError(null);
    return api
      .getPilots(rfqId)
      .then((res) => mine === request.current && setData(res))
      .catch((err) => mine === request.current && setError(err.message));
  }, [rfqId]);
  useEffect(() => {
    load();
    return () => {
      request.current += 1;
    };
  }, [load]);

  const act = async (action, message) => {
    setBusy(true);
    try {
      await action();
      showToast(message, 'success');
      await Promise.all([load(), onChanged()]);
      return true;
    } catch (err) {
      showToast(err.message, 'warn');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const keyOf = (c) => `${c.dispatch_id} ${c.cluster_id}`;
  const cluster = data?.clusters.find((c) => keyOf(c) === chosen) || data?.clusters[0];
  const open = data?.pilots.filter((p) => p.status === 'running' || p.status === 'failed') || [];
  const nameOf = (id) => rfqDetail.dispatches.find((d) => d.provider_id === id)?.provider_name || id;

  const record = async (e) => {
    e.preventDefault();
    const saved = await act(
      () =>
        api.createBenchmark({
          ...form,
          rfq_id: rfqId,
          nccl_busbw_gbps: Number(form.nccl_busbw_gbps),
          tokens_per_sec: Number(form.tokens_per_sec),
          storage_read_gbps: Number(form.storage_read_gbps),
        }),
      'Typed-in result saved'
    );
    if (saved) setForm((f) => ({ ...EMPTY, provider_id: f.provider_id }));
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <div className="space-y-4">
        <section className="space-y-2.5 rounded-lg border border-hairline bg-obsidian/80 p-3.5 text-xs">
          <h3 className="flex items-center gap-1.5 font-semibold text-ivory">
            <Gauge className="h-4 w-4 text-champagne" /> Measure a pilot
          </h3>
          {error ? (
            <LoadError message={error} onRetry={load} />
          ) : !data ? (
            <p role="status" className="text-muted">Loading...</p>
          ) : !cluster ? (
            <p className="text-muted">
              No {data.gpu_label} cluster is connected at these suppliers' sites. Connect one on the GPU Health page, or type the
              result in below.
            </p>
          ) : (
            <>
              <label className="block space-y-1 text-muted">
                <span>Connected cluster</span>
                <select className={field} value={keyOf(cluster)} onChange={(e) => setChosen(e.target.value)}>
                  {data.clusters.map((c) => (
                    <option key={keyOf(c)} value={keyOf(c)}>{c.name}, {c.site_name}{c.is_sample ? ' (SAMPLE)' : ''}</option>
                  ))}
                </select>
              </label>
              <p className="text-muted">
                {cluster.is_sample
                  ? 'Sample cluster: the result uses the past 24 hours of made-up readings and is ready at once.'
                  : 'The result appears by itself after 24 hours. The supplier is not told which client it is for.'}
              </p>
              <button
                type="button"
                disabled={busy}
                className={PRIMARY}
                onClick={() =>
                  act(
                    () => api.startPilot({ dispatch_id: cluster.dispatch_id, cluster_id: cluster.cluster_id, hours: 24 }),
                    cluster.is_sample ? 'Sample result ready' : 'Pilot started'
                  )
                }
              >
                Start 24-hour pilot
              </button>
            </>
          )}
          {open.map((p) => (
            <div key={p.pilot_id} className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2.5">
              <span className="text-muted">
                <strong className="text-ivory">{p.cluster_name}</strong>{' '}
                {p.status === 'running' ? `is being measured until ${formatDate(p.ends_at, true)}` : `gave no result: ${p.problem}`}
              </span>
              {p.status === 'running' && (
                <span className="flex gap-2">
                  <button type="button" disabled={busy} className={PLAIN} onClick={() => act(() => api.pilotStep(p.pilot_id, 'finish'), 'Pilot finished')}>Finish now</button>
                  <button type="button" disabled={busy} className={PLAIN} onClick={() => act(() => api.pilotStep(p.pilot_id, 'cancel'), 'Pilot cancelled')}>Cancel</button>
                </span>
              )}
            </div>
          ))}
        </section>

        <details className="rounded-lg border border-hairline bg-obsidian/80 p-3.5 text-xs">
          <summary className="cursor-pointer font-medium text-ivory">Type a result in instead</summary>
          <form onSubmit={record} className="mt-3 space-y-2.5">
            <p className="text-muted">For a supplier without a connected cluster. It is marked as typed in, not measured.</p>
            <select aria-label="Supplier" value={form.provider_id} onChange={(e) => setForm({ ...form, provider_id: e.target.value })} className={field}>
              {rfqDetail.dispatches.map((d) => <option key={d.dispatch_id} value={d.provider_id}>{d.provider_name} ({d.facility_id})</option>)}
            </select>
            <div className="grid grid-cols-3 gap-2">
              {FIGURES.map(([key, label, unit]) => (
                <label key={key} className="space-y-1">
                  <span className="text-[10px] text-muted">{label}, {unit}</span>
                  <input required type="number" min="0" step="any" className={`${field} font-mono`} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
                </label>
              ))}
            </div>
            <label className="block space-y-1">
              <span className="text-[10px] text-muted">Who ran the test</span>
              <input required maxLength={120} className={field} value={form.verified_by} onChange={(e) => setForm({ ...form, verified_by: e.target.value })} />
            </label>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex items-center gap-1.5 text-muted">
                <input type="checkbox" checked={form.thermal_throttle_detected} onChange={(e) => setForm({ ...form, thermal_throttle_detected: e.target.checked })} className="accent-amber-500" />
                Heat slowed the GPUs down
              </label>
              <button disabled={busy} className={PRIMARY}>Save result</button>
            </div>
          </form>
        </details>
      </div>

      <div className="space-y-2">
        {rfqDetail.benchmarks.length === 0 ? (
          <div className="rounded-lg border border-hairline bg-obsidian/60 p-6 text-center text-xs text-muted">
            No pilot results yet for {rfqDetail.anonymized_code}.
          </div>
        ) : (
          rfqDetail.benchmarks.map((b) => (
            <div key={b.benchmark_id} className={`rounded-lg border border-hairline bg-obsidian/80 p-3 text-xs ${b.is_replaced ? 'opacity-70' : ''}`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-ivory">{nameOf(b.provider_id)}</span>
                <span className="rounded border border-hairline bg-panel px-1.5 py-0.5 text-[10px] font-medium text-ivory">
                  {b.source === 'measured' ? 'Measured' : 'Typed in, not measured'}
                </span>
                {b.is_sample && <SampleTag />}
                {b.is_replaced && <span className="text-[10px] text-muted">Replaced by the measured result</span>}
              </div>
              <dl className="mt-2 grid grid-cols-3 gap-2">
                {FIGURES.map(([key, label, unit]) => (
                  <div key={key}>
                    <dt className="text-[10px] text-muted">{label}</dt>
                    <dd className="font-mono text-[11px] tabular-nums text-ivory">{b[key].toLocaleString('en-IN')} {unit}</dd>
                  </div>
                ))}
              </dl>
              <p className={`mt-2 text-[11px] ${b.thermal_throttle_detected ? 'font-medium text-amber-800 dark:text-amber-300' : 'text-muted'}`}>
                {b.thermal_throttle_detected ? 'Heat slowed some GPUs down' : 'No slowdown from heat'}
              </p>
              {b.source === 'measured' && (
                <p className={`text-[11px] ${b.coverage_pct < 90 ? 'font-medium text-amber-800 dark:text-amber-300' : 'text-muted'}`}>
                  Middle value of {b.test_runs} test {b.test_runs === 1 ? 'run' : 'runs'}. Readings cover {b.coverage_pct}% of {b.hours} hours
                  {b.coverage_pct < 90 ? ', so treat this as incomplete' : ''}.
                </p>
              )}
              <p className="mt-1 text-[10px] text-muted">{b.verified_by} · {formatDate(b.created_at, true)}</p>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
