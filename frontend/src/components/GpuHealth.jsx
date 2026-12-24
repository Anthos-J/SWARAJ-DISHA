import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Clock, Plus, WifiOff, XCircle } from 'lucide-react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import { formatDate } from '../utils/formatters';
import Dialog from './Dialog';
import LoadError from './LoadError';
import SampleTag from './SampleTag';

const REFRESH_MS = 60_000;
const PRIMARY = 'rounded-lg bg-ctaBg px-3 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50';
const PLAIN = 'rounded-lg border border-hairline px-3 py-1.5 text-xs font-medium text-ivory hover:border-champagne disabled:opacity-50';
const RED = 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300';
const AMBER = 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200';
const GREY = 'border-hairline bg-obsidian text-muted';
const STATUS = {
  ok: ['No problems', CheckCircle2, 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200'],
  warning: ['Warning', AlertTriangle, AMBER],
  fault: ['Fault', XCircle, RED],
  silent: ['No signal', WifiOff, RED],
  waiting: ['Waiting for first reading', Clock, GREY],
};

const show = (value, unit) => (value === null || value === undefined ? 'Not reported' : `${value.toLocaleString('en-IN')}${unit}`);
const clock = (iso) => new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });

export default function GpuHealth() {
  const { showToast } = useAtlas();
  const { isOps } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [chosen, setChosen] = useState(null);
  const [connecting, setConnecting] = useState(false);
  const [removing, setRemoving] = useState(null);
  const request = useRef(0);

  const load = useCallback(() => {
    const mine = ++request.current;
    return api
      .getGpuHealth()
      .then((res) => {
        if (mine !== request.current) return;
        setData(res);
        setError(null);
      })
      .catch((err) => mine === request.current && setError(err.message));
  }, []);
  useEffect(() => {
    load();
    const timer = window.setInterval(() => document.visibilityState === 'visible' && load(), REFRESH_MS);
    return () => {
      window.clearInterval(timer);
      request.current += 1; // ignore an answer that arrives after leaving the page
    };
  }, [load]);

  if (error && !data) {
    return (
      <div className="flex h-full items-center justify-center bg-obsidian text-center">
        <LoadError message={error} onRetry={load} />
      </div>
    );
  }
  if (!data) {
    return <div role="status" className="flex h-full items-center justify-center bg-obsidian text-sm text-muted">Loading GPU health...</div>;
  }

  const cluster = data.clusters.find((c) => c.cluster_id === chosen) || data.clusters[0];
  const disconnect = async () => {
    try {
      await api.disconnectCluster(removing.cluster_id);
      showToast(`Disconnected ${removing.name}`, 'success');
      setRemoving(null);
      load();
    } catch (err) {
      showToast(err.message, 'warn');
    }
  };

  return (
    <div className="h-full space-y-4 overflow-y-auto bg-obsidian p-4 pb-12 lg:p-6 lg:pb-12">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ivory">GPU Health</h1>
          <p className="mt-1 text-xs text-muted">
            How busy the connected GPUs are, how much power they use, and any faults. Readings are kept for {data.keep_days} days.
          </p>
        </div>
        {isOps && (
          <button type="button" className={`${PRIMARY} flex items-center gap-1.5`} onClick={() => setConnecting(true)}>
            <Plus className="h-3.5 w-3.5" /> Connect a cluster
          </button>
        )}
      </div>

      {data.is_sample && (
        <div className={`flex items-start gap-2 rounded-lg border px-3 py-2.5 text-xs ${AMBER}`}>
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>
            <strong>These are sample readings.</strong> No machine is connected yet, so they say nothing about ESDS's real
            sites. Samples disappear when the first real cluster is connected.
          </p>
        </div>
      )}
      {error && <p role="alert" className="text-xs text-red-700 dark:text-red-300">Could not refresh: {error}</p>}

      {!cluster ? (
        <p className="rounded-xl border border-dashed border-hairline bg-panel p-8 text-center text-xs text-muted">
          No cluster is connected.{isOps ? ' Select Connect a cluster to start.' : ' An Ops Admin can connect one.'}
        </p>
      ) : (
        <>
          <ul className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {data.clusters.map((c) => (
              <li key={c.cluster_id}>
                <button
                  type="button"
                  aria-pressed={c === cluster}
                  onClick={() => setChosen(c.cluster_id)}
                  className={`h-full w-full rounded-xl border bg-panel p-4 text-left ${c === cluster ? 'border-champagne' : 'border-hairline hover:border-champagne/60'}`}
                >
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-ivory">{c.name}</span>
                    <StatusTag status={c.status} />
                    {c.is_sample && <SampleTag />}
                  </span>
                  <span className="mt-1 block text-xs text-muted">{c.site_name}</span>
                  <span className="mt-2 block text-xs text-muted">
                    <span className="font-mono text-ivory">{c.gpus_reporting} of {c.gpu_count}</span> {c.gpu_label} GPUs reporting
                    {c.last_seen && ` · last reading ${clock(c.last_seen)}`}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <ClusterDetail cluster={cluster} onDisconnect={isOps && !cluster.is_sample ? () => setRemoving(cluster) : null} />
        </>
      )}

      {connecting && <ConnectDialog onClose={() => setConnecting(false)} onDone={load} showToast={showToast} />}
      {removing && (
        <Dialog labelledBy="remove-title" onClose={() => setRemoving(null)} className="max-w-md">
          <div className="space-y-4 p-5">
            <h2 id="remove-title" className="font-display text-base font-semibold text-ivory">Disconnect {removing.name}?</h2>
            <p className="text-xs text-muted">
              Its key stops working, its readings are deleted and a running pilot is cancelled. Finished pilot results stay.
              This cannot be undone.
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" className={PLAIN} onClick={() => setRemoving(null)}>Go back</button>
              <button type="button" className={PRIMARY} onClick={disconnect}>Disconnect and delete readings</button>
            </div>
          </div>
        </Dialog>
      )}
    </div>
  );
}

function StatusTag({ status }) {
  const [label, Icon, tone] = STATUS[status];
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] font-medium ${tone}`}>
      <Icon className="h-3 w-3" /> {label}
    </span>
  );
}

function ClusterDetail({ cluster, onDisconnect }) {
  const problems = cluster.nodes.flatMap((n) => n.problems.map((p) => ({ ...p, node: n.node })));
  const missing = cluster.gpu_count - cluster.nodes.reduce((sum, n) => sum + n.gpu_count, 0);
  return (
    <section aria-label={cluster.name} className="space-y-4">
      <div className="rounded-xl border border-hairline bg-panel p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="flex items-center gap-2 font-display text-sm font-semibold text-ivory">
            {cluster.name} {cluster.is_sample && <SampleTag />}
          </h2>
          {onDisconnect && <button type="button" className={PLAIN} onClick={onDisconnect}>Disconnect</button>}
        </div>
        <dl className="mt-3 grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Figure label="GPU use now" value={show(cluster.gpu_util_pct, '%')} />
          <Figure label="Power now" value={show(cluster.power_kw, ' kW')} />
          <Figure label="GPUs reporting" value={`${cluster.gpus_reporting} of ${cluster.gpu_count}`} />
          <Figure label="Problems" value={problems.length + (missing > 0 ? 1 : 0)} />
        </dl>
        {(problems.length > 0 || missing > 0) && (
          <ul className="mt-3 space-y-1.5 border-t border-hairline pt-3 text-xs">
            {problems.map((p) => (
              <li key={`${p.node}${p.text}`} className="flex flex-wrap items-center gap-2 text-ivory">
                <StatusTag status={p.level} />
                <span className="font-mono">{p.node}</span>
                {p.level !== 'silent' && <span>{p.text}</span>}
              </li>
            ))}
            {missing > 0 && <li className="text-muted">{missing} GPUs have never sent a reading.</li>}
          </ul>
        )}
        {cluster.consent && (
          <p className="mt-3 text-[11px] text-muted">
            Partner consent: {cluster.consent.given_by}, {formatDate(cluster.consent.given_on)} ({cluster.consent.reference})
          </p>
        )}
      </div>

      {cluster.history.length > 0 && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <HourChart title="GPU use, last 24 hours" unit="%" field="gpu_util_pct" rows={cluster.history} domain={[0, 100]} isSample={cluster.is_sample} />
          <HourChart title="GPU power, last 24 hours" unit=" kW" field="power_kw" rows={cluster.history} domain={[0, 'auto']} isSample={cluster.is_sample} />
        </div>
      )}

      {cluster.nodes.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
          <table className="w-full min-w-[760px] text-left text-xs">
            <caption className="p-4 pb-2 text-left font-display text-sm font-semibold text-ivory">Servers</caption>
            <thead className="border-b border-hairline text-[11px] text-muted">
              <tr>
                {['Server', 'Status', 'GPU use', 'Hottest GPU', 'Power', 'InfiniBand links', 'Last reading'].map((h) => (
                  <th key={h} scope="col" className="px-4 py-2 font-medium">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {cluster.nodes.map((n) => (
                <tr key={n.node} className="text-ivory">
                  <th scope="row" className="px-4 py-2 font-mono font-medium">{n.node}</th>
                  <td className="px-4 py-2">
                    <StatusTag status={n.status} />
                    {n.not_reported.length > 0 && <div className="mt-1 text-[10px] text-muted">Not reported: {n.not_reported.join(', ')}</div>}
                  </td>
                  <td className="px-4 py-2 font-mono tabular-nums">{show(n.gpu_util_pct, '%')}</td>
                  <td className="px-4 py-2 font-mono tabular-nums">{show(n.gpu_temp_c_max, ' °C')}</td>
                  <td className="px-4 py-2 font-mono tabular-nums">{show(n.power_kw, ' kW')}</td>
                  <td className="px-4 py-2 font-mono tabular-nums">
                    {n.ib_links_total === null ? 'Not reported' : `${n.ib_links_up} of ${n.ib_links_total} up`}
                  </td>
                  <td className="px-4 py-2 font-mono tabular-nums text-muted">{clock(n.at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Figure({ label, value }) {
  return (
    <div>
      <dt className="text-[11px] text-muted">{label}</dt>
      <dd className="font-mono text-lg font-semibold tabular-nums text-ivory">{value}</dd>
    </div>
  );
}

// One line per chart, so use and power never share an axis
function HourChart({ title, unit, field, rows, domain, isSample }) {
  const { theme } = useAtlas();
  const dark = theme === 'dark';
  const axis = dark ? '#A8A29E' : '#475569';
  const line = dark ? '#D6B472' : '#B48A3E';
  if (rows.every((r) => r[field] === null)) {
    return (
      <div className="rounded-xl border border-hairline bg-panel p-4 text-xs text-muted">
        <h3 className="mb-2 font-display text-sm font-semibold text-ivory">{title}</h3>
        Not reported
      </div>
    );
  }
  return (
    <div className="min-w-0 rounded-xl border border-hairline bg-panel p-4">
      <h3 className="mb-2 flex items-center gap-2 font-display text-sm font-semibold text-ivory">
        {title} {isSample && <SampleTag />}
      </h3>
      <div className="h-48 w-full" aria-hidden="true">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
            <CartesianGrid stroke={dark ? '#2A2622' : '#E2E8F0'} vertical={false} />
            <XAxis dataKey="at" tickFormatter={clock} stroke={axis} fontSize={11} minTickGap={48} />
            <YAxis domain={domain} stroke={axis} fontSize={11} width={52} tickFormatter={(v) => `${v}${unit}`} />
            <Tooltip content={<HourTooltip unit={unit} />} cursor={{ stroke: axis, strokeWidth: 1 }} />
            <Line type="linear" dataKey={field} stroke={line} strokeWidth={2} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-muted hover:text-ivory">Show as a table</summary>
        <div className="mt-2 max-h-48 overflow-y-auto">
          <table className="w-full text-left">
            <thead className="text-muted"><tr><th scope="col" className="font-medium">Hour from</th><th scope="col" className="font-medium">Average</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.at} className="font-mono tabular-nums text-ivory"><td>{formatDate(r.at, true)}</td><td>{show(r[field], unit)}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

function HourTooltip({ active, payload, unit }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-hairline bg-panel px-3 py-2 text-xs shadow-panel">
      <div className="text-muted">Hour from {clock(payload[0].payload.at)}</div>
      <div className="font-mono font-semibold tabular-nums text-ivory">{show(payload[0].value, unit)}</div>
    </div>
  );
}

function ConnectDialog({ onClose, onDone, showToast }) {
  const [options, setOptions] = useState(null); // { sites, gpus }
  const [error, setError] = useState(null);
  const [form, setForm] = useState({ facility_id: '', name: '', gpu_label: '', gpu_count: '', public_key: '', given_by: '', given_on: '', reference: '' });
  const [busy, setBusy] = useState(false);
  const [clusterId, setClusterId] = useState(null);
  const set = (field) => (e) => setForm((f) => ({ ...f, [field]: e.target.value }));

  const load = useCallback(() => {
    setError(null);
    api
      .getMap()
      .then((res) =>
        setOptions({
          sites: res.features.map((f) => f.properties).sort((a, b) => a.site_name.localeCompare(b.site_name)),
          gpus: res.meta.gpus,
        })
      )
      .catch((err) => setError(err.message));
  }, []);
  useEffect(load, [load]);

  const site = options?.sites.find((s) => s.facility_id === form.facility_id);
  const isPartner = site && site.provider_id !== 'PRV_ESDS';

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const { given_by, given_on, reference, ...cluster } = form;
      const res = await api.connectCluster({
        ...cluster,
        gpu_count: Number(form.gpu_count),
        public_key: form.public_key.trim(),
        consent: isPartner ? { given_by, given_on, reference } : null,
      });
      setClusterId(res.cluster_id);
      onDone();
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog labelledBy="connect-title" onClose={onClose} className="max-w-lg">
      <div className="max-h-[85vh] overflow-y-auto p-5">
        <h2 id="connect-title" className="font-display text-base font-semibold text-ivory">Connect a cluster</h2>
        {clusterId ? (
          <div className="mt-3 space-y-3 text-xs text-muted">
            <p>Connected. Its cluster ID is <strong className="font-mono text-ivory">{clusterId}</strong>.</p>
            <p>Start the agent on each GPU server. Replace the web address with this app's own:</p>
            <pre className="overflow-x-auto rounded-lg border border-hairline bg-obsidian p-3 font-mono text-[11px] text-ivory">
              {`python gpu_agent.py run --url https://YOUR-ADDRESS --cluster ${clusterId} --key-file cluster.key`}
            </pre>
            <div className="flex justify-end"><button type="button" className={PRIMARY} onClick={onClose}>Done</button></div>
          </div>
        ) : error ? (
          <div className="mt-4"><LoadError message={error} onRetry={load} /></div>
        ) : !options ? (
          <p role="status" className="mt-3 text-xs text-muted">Loading sites...</p>
        ) : (
          <form onSubmit={submit} className="mt-3 space-y-3">
            <p className="text-xs text-muted">
              First run <code className="font-mono text-ivory">scripts/gpu_agent.py key</code> on a server of the cluster. It keeps
              the private key there and prints a public key for this form.
            </p>
            <Field label="Site">
              <select required className="atlas-input" value={form.facility_id} onChange={set('facility_id')}>
                <option value="" disabled>Choose a site</option>
                {options.sites.map((s) => <option key={s.facility_id} value={s.facility_id}>{s.site_name} ({s.facility_id})</option>)}
              </select>
            </Field>
            <Field label="Cluster name"><input required maxLength={80} className="atlas-input" value={form.name} onChange={set('name')} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="GPU model">
                <select required className="atlas-input" value={form.gpu_label} onChange={set('gpu_label')}>
                  <option value="" disabled>Choose a GPU</option>
                  {options.gpus.map((g) => <option key={g}>{g}</option>)}
                </select>
              </Field>
              <Field label="Number of GPUs"><input required type="number" min="1" max="1000000" className="atlas-input font-mono" value={form.gpu_count} onChange={set('gpu_count')} /></Field>
            </div>
            <Field label="Public key"><input required maxLength={100} className="atlas-input font-mono" value={form.public_key} onChange={set('public_key')} /></Field>
            {isPartner && (
              <fieldset className="space-y-3 rounded-lg border border-hairline p-3">
                <legend className="px-1 text-xs font-medium text-ivory">Partner's consent to share readings</legend>
                <Field label="Who agreed"><input required maxLength={120} className="atlas-input" value={form.given_by} onChange={set('given_by')} /></Field>
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Date"><input required type="date" className="atlas-input" value={form.given_on} onChange={set('given_on')} /></Field>
                  <Field label="Where it is written down"><input required maxLength={120} className="atlas-input" value={form.reference} onChange={set('reference')} /></Field>
                </div>
              </fieldset>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" className={PLAIN} onClick={onClose}>Go back</button>
              <button disabled={busy} className={PRIMARY}>{busy ? 'Connecting...' : 'Connect'}</button>
            </div>
          </form>
        )}
      </div>
    </Dialog>
  );
}

function Field({ label, children }) {
  return (
    <label className="block space-y-1 text-xs text-muted">
      <span>{label}</span>
      {children}
    </label>
  );
}
