import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Briefcase,
  CheckCircle2,
  Copy,
  ExternalLink,
  Gauge,
  Info,
  Lock,
  Send,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { formatDate, formatInterconnect, formatRate } from '../utils/formatters';

export default function BlindRFQDealRoom({ shortlistIds, briefFields, requiresFabric, extraQuestions, onClearQuestions }) {
  const { activeRfqId, setActiveRfqId, activeMatch, setBrokerageSeedRate, showToast } = useAtlas();
  const [rfqList, setRfqList] = useState([]);
  const [rfqDetail, setRfqDetail] = useState(null);
  const [subTab, setSubTab] = useState('quotes'); // 'quotes' | 'goodput'
  const [busy, setBusy] = useState(false);
  const [supplierNotes, setSupplierNotes] = useState('');
  const [internalNotes, setInternalNotes] = useState('');
  const [nameWarning, setNameWarning] = useState(null);

  const [benchForm, setBenchForm] = useState({
    provider_id: '',
    nccl_busbw_gbps: 340,
    tokens_per_sec: 1850,
    storage_read_gbps: 80,
    thermal_throttle_detected: false,
    verified_by: 'ESDS AI Systems Team',
  });

  const refreshList = async () => {
    try {
      const res = await api.listRFQs();
      setRfqList(res.rfqs || []);
      if (!activeRfqId && res.rfqs?.length) {
        setActiveRfqId(res.rfqs[0].rfq_id);
      }
    } catch {
      // ignore
    }
  };

  const detailRequestRef = useRef(0);
  const refreshDetail = async (id) => {
    if (!id) return;
    const requestId = ++detailRequestRef.current; // a slower, older answer must not win
    try {
      const det = await api.getRFQ(id);
      if (requestId !== detailRequestRef.current) return;
      setRfqDetail(det);
      if (det.dispatches?.length && !benchForm.provider_id) {
        setBenchForm((f) => ({ ...f, provider_id: det.dispatches[0].provider_id }));
      }
    } catch {
      if (requestId === detailRequestRef.current) setRfqDetail(null);
    }
  };

  useEffect(() => {
    refreshList();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!activeRfqId) return undefined;
    refreshDetail(activeRfqId);
    // Suppliers quote in another tab, so load new quotes when the user comes back to this one
    const onReturn = () => {
      if (document.visibilityState === 'visible') refreshDetail(activeRfqId);
    };
    document.addEventListener('visibilitychange', onReturn);
    window.addEventListener('focus', onReturn);
    return () => {
      document.removeEventListener('visibilitychange', onReturn);
      window.removeEventListener('focus', onReturn);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRfqId]);

  const handleDispatch = async (acknowledgeNameWarning = false) => {
    if (!shortlistIds.length) {
      showToast('Shortlist at least 1 facility before dispatching a Blind RFQ.', 'warn');
      return;
    }
    setBusy(true);
    setNameWarning(null);
    try {
      const created = await api.createRFQ({
        brief_id: briefFields.brief_id,
        facility_ids: shortlistIds,
        client_label: activeMatch?.client_name || 'Enterprise AI Prospect',
        is_confidential: briefFields.is_confidential,
        gpu_label: briefFields.gpu_label,
        gpu_count: briefFields.gpu_count,
        contract_months: briefFields.contract_months,
        timeline_weeks: briefFields.timeline_weeks,
        compliance_required: briefFields.compliance_required,
        residency_country: briefFields.residency_country,
        ownership_mode: briefFields.ownership_mode,
        requires_high_speed_fabric: requiresFabric,
        supplier_notes: supplierNotes.trim() || null,
        sovereignty_questions: extraQuestions,
        internal_notes: internalNotes.trim() || null,
        acknowledge_name_warning: acknowledgeNameWarning,
      });
      setSupplierNotes('');
      setInternalNotes('');
      onClearQuestions();
      setActiveRfqId(created.rfq_id);
      setRfqDetail(created);
      await refreshList();
      showToast(`Dispatched Blind RFQ ${created.anonymized_code} (${created.dispatches.length} links)`, 'success');
    } catch (err) {
      if (err.status === 409) setNameWarning(err.message);
      else showToast(err.message, 'warn');
    } finally {
      setBusy(false);
    }
  };

  const handleCloseRfq = async () => {
    if (!rfqDetail) return;
    if (!window.confirm(`Close ${rfqDetail.anonymized_code}? Every supplier link stops working. This cannot be undone.`)) return;
    try {
      await api.closeRFQ(rfqDetail.rfq_id);
      await Promise.all([refreshDetail(rfqDetail.rfq_id), refreshList()]);
      showToast(`Closed ${rfqDetail.anonymized_code}. Supplier links no longer work.`, 'success');
    } catch (err) {
      showToast(err.message, 'warn');
    }
  };

  const changeLink = async (dispatch, action) => {
    if (
      action === 'revoke' &&
      !window.confirm(`Withdraw the link for ${dispatch.provider_name}? It stops working now. You can send a new one later.`)
    )
      return;
    try {
      await (action === 'revoke' ? api.revokeSupplierLink : api.renewSupplierLink)(dispatch.dispatch_id);
      await refreshDetail(rfqDetail.rfq_id);
      showToast(
        action === 'revoke' ? 'Supplier link withdrawn' : 'New supplier link ready. The old one no longer works.',
        'success'
      );
    } catch (err) {
      showToast(err.message, 'warn');
    }
  };

  const handleRecordBenchmark = async (e) => {
    e.preventDefault();
    if (!rfqDetail) return;
    try {
      await api.createBenchmark({
        rfq_id: rfqDetail.rfq_id,
        provider_id: benchForm.provider_id || rfqDetail.dispatches[0]?.provider_id,
        nccl_busbw_gbps: Number(benchForm.nccl_busbw_gbps),
        tokens_per_sec: Number(benchForm.tokens_per_sec),
        storage_read_gbps: Number(benchForm.storage_read_gbps),
        thermal_throttle_detected: Boolean(benchForm.thermal_throttle_detected),
        verified_by: benchForm.verified_by,
      });
      await refreshDetail(rfqDetail.rfq_id);
      showToast('Proof-of-Goodput pilot benchmark recorded', 'success');
    } catch (err) {
      showToast(err.message, 'warn');
    }
  };

  const copyLink = (path) => {
    const fullUrl = `${window.location.origin}${path}`;
    navigator.clipboard?.writeText(fullUrl).then(() => showToast('Vendor quote link copied', 'success'));
  };

  return (
    <div className="rounded-xl border border-hairline bg-panel p-4 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-champagne">
            <Lock className="h-3.5 w-3.5" />
            ESDS Blind RFQ Brokerage Deal Room
          </div>
          <h2 className="font-display text-base font-semibold text-ivory">
            Dispatch Anonymized RFQs &amp; Track Vendor Quotes / Pilot Goodput
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {rfqList.length > 0 && (
            <select
              value={activeRfqId || ''}
              onChange={(e) => setActiveRfqId(e.target.value)}
              className="h-9 rounded-lg border border-hairline bg-obsidian px-3 font-mono text-xs text-ivory"
            >
              {rfqList.map((r) => (
                <option key={r.rfq_id} value={r.rfq_id}>
                  {r.anonymized_code} ({r.quoted_count}/{r.dispatch_count} quoted{r.status === 'closed' ? ', closed' : ''})
                </option>
              ))}
            </select>
          )}
          <button
            disabled={busy || !shortlistIds.length}
            onClick={() => handleDispatch(false)}
            className="flex h-9 items-center gap-1.5 rounded-lg bg-ctaBg px-4 text-xs font-semibold text-ctaFg hover:opacity-90 disabled:opacity-50 shadow-glow"
          >
            <Send className="h-3.5 w-3.5" />
            <span>{busy ? 'Dispatching...' : `Dispatch Blind RFQ (${shortlistIds.length})`}</span>
          </button>
        </div>
      </div>

      {/* Notes for the next RFQ */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-muted">Supplier notes (every invited supplier sees these)</span>
          <textarea
            rows={2}
            maxLength={2000}
            value={supplierNotes}
            onChange={(e) => {
              setSupplierNotes(e.target.value);
              setNameWarning(null);
            }}
            placeholder="Technical or delivery details. Leave out the client's name."
            className="w-full rounded-lg border border-hairline bg-obsidian p-2 text-xs text-ivory focus:border-champagne/60 focus:outline-none"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-muted">Internal notes (ESDS only, never sent)</span>
          <textarea
            rows={2}
            maxLength={4000}
            value={internalNotes}
            onChange={(e) => setInternalNotes(e.target.value)}
            className="w-full rounded-lg border border-hairline bg-obsidian p-2 text-xs text-ivory focus:border-champagne/60 focus:outline-none"
          />
        </label>
      </div>
      {extraQuestions.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-hairline bg-elevated/70 px-3 py-2 text-xs text-ivory">
          <span>{extraQuestions.length} sovereignty questions will be sent with the next RFQ.</span>
          <button
            onClick={onClearQuestions}
            className="rounded border border-hairline px-2 py-0.5 font-medium text-muted hover:text-ivory"
          >
            Remove
          </button>
        </div>
      )}
      {nameWarning && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
          <span>{nameWarning}</span>
          <button
            disabled={busy}
            onClick={() => handleDispatch(true)}
            className="rounded border border-red-400 px-2 py-1 font-medium hover:bg-red-100 disabled:opacity-50 dark:hover:bg-red-500/20"
          >
            Send anyway
          </button>
        </div>
      )}

      {rfqDetail ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-hairline bg-obsidian/80 px-3.5 py-2 text-xs">
            <div className="flex flex-wrap items-center gap-3">
              <span className="font-mono font-semibold text-champagne">{rfqDetail.anonymized_code}</span>
              <span className="text-muted">
                {rfqDetail.spec_snapshot.gpu_count}× {rfqDetail.spec_snapshot.gpu_label} ·{' '}
                {rfqDetail.spec_snapshot.cluster_power_mw} MW · {rfqDetail.spec_snapshot.contract_months} mo ·{' '}
                {rfqDetail.spec_snapshot.timeline_weeks} wks ·{' '}
                {rfqDetail.spec_snapshot.compliance_required?.join(', ') || 'No compliance tags'}
              </span>
              {rfqDetail.status === 'closed' ? (
                <span className="rounded border border-hairline bg-elevated px-2 py-0.5 text-[10px] font-semibold uppercase text-muted">
                  Closed
                </span>
              ) : (
                <button
                  onClick={handleCloseRfq}
                  className="inline-flex items-center gap-1 rounded border border-hairline px-2 py-0.5 text-[10px] text-muted hover:text-ivory"
                >
                  <XCircle className="h-3 w-3" /> Close RFQ
                </button>
              )}
            </div>
            <div className="flex gap-1 rounded-lg border border-hairline bg-panel p-0.5">
              <button
                onClick={() => setSubTab('quotes')}
                className={`rounded px-2.5 py-1 text-[11px] font-medium ${
                  subTab === 'quotes' ? 'bg-elevated text-champagne' : 'text-muted hover:text-ivory'
                }`}
              >
                Vendor Quotes ({rfqDetail.dispatches.length})
              </button>
              <button
                onClick={() => setSubTab('goodput')}
                className={`rounded px-2.5 py-1 text-[11px] font-medium ${
                  subTab === 'goodput' ? 'bg-elevated text-champagne' : 'text-muted hover:text-ivory'
                }`}
              >
                Proof-of-Goodput ({rfqDetail.benchmarks.length})
              </button>
            </div>
          </div>

          {(rfqDetail.spec_snapshot.internal_notes || rfqDetail.spec_snapshot.notes) && (
            <div className="rounded-lg border border-hairline bg-obsidian/60 px-3.5 py-2 text-xs text-muted">
              <strong className="text-ivory">Internal notes:</strong>{' '}
              {rfqDetail.spec_snapshot.internal_notes || rfqDetail.spec_snapshot.notes}
            </div>
          )}

          {subTab === 'quotes' ? (
            <div className="overflow-x-auto rounded-lg border border-hairline">
              <table className="w-full min-w-[820px] text-left text-xs">
                <thead className="border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
                  <tr>
                    <th className="px-3 py-2">Partner / Site</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Binding Quote &amp; Fair-Market Check</th>
                    <th className="px-3 py-2">Handover</th>
                    <th className="px-3 py-2">SLA / Spares</th>
                    <th className="px-3 py-2">Confirmed Interconnect</th>
                    <th className="px-3 py-2">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline/60 bg-obsidian/50">
                  {rfqDetail.dispatches.map((d) => (
                    <tr key={d.dispatch_id} className="hover:bg-elevated/40">
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-ivory">{d.provider_name}</div>
                        <div className="text-[10px] text-muted">{d.site_name} ({d.country})</div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span
                          className={`inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[10px] uppercase ${
                            d.status === 'quoted'
                              ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300'
                              : 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300'
                          }`}
                        >
                          {d.status === 'quoted' && <CheckCircle2 className="h-3 w-3" />}
                          {d.status}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono font-semibold text-champagne tabular-nums">
                        {d.quoted_usd_hr != null ? (
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span>{formatRate(d.quoted_usd_hr)}</span>
                              {d.fair_price_eval && <FairMarketBadge evalObj={d.fair_price_eval} />}
                            </div>
                            <div className="text-[10px] font-normal text-muted">
                              {d.commitment_offered || 'Committed'}
                            </div>
                          </div>
                        ) : (
                          'Awaiting Quote'
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-ivory">
                        {d.handover_weeks != null ? `${d.handover_weeks} wks` : '—'}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-ivory">
                        {d.sla_uptime_pct != null
                          ? `${d.sla_uptime_pct}% / ${d.spare_node_pct != null ? `${d.spare_node_pct}%` : 'spares not stated'}`
                          : '—'}
                      </td>
                      <td className="px-3 py-2.5 text-ivory">
                        {formatInterconnect(d.interconnect_confirmed)}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {d.link_state !== 'open' ? (
                            <span className="text-[10px] text-muted">
                              {{ closed: 'RFQ closed', revoked: 'Link withdrawn', expired: 'Link expired' }[d.link_state]}
                            </span>
                          ) : (
                          <>
                          <a
                            href={d.quote_path}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 rounded border border-champagne/40 bg-champagne/10 px-2 py-1 text-[10px] font-medium text-champagne hover:bg-champagne/20"
                          >
                            <span>Portal</span>
                            <ExternalLink className="h-3 w-3" />
                          </a>
                          <button
                            onClick={() => copyLink(d.quote_path)}
                            title="Copy vendor portal link"
                            className="rounded border border-hairline bg-panel p-1 text-muted hover:text-ivory"
                          >
                            <Copy className="h-3 w-3" />
                          </button>
                          </>
                          )}
                          {d.link_state !== 'closed' && (
                            <button
                              onClick={() => changeLink(d, d.link_state === 'open' ? 'revoke' : 'renew')}
                              className="rounded border border-hairline bg-panel px-2 py-1 text-[10px] text-ivory hover:border-champagne"
                            >
                              {d.link_state === 'open' ? 'Withdraw' : 'New link'}
                            </button>
                          )}
                          {d.quoted_usd_hr != null && (
                            <button
                              onClick={() => {
                                setBrokerageSeedRate({
                                  rate: Number(d.quoted_usd_hr),
                                  providerName: d.provider_name,
                                  gpuLabel: rfqDetail.spec_snapshot?.gpu_label,
                                  gpuCount: rfqDetail.spec_snapshot?.gpu_count,
                                  contractMonths: rfqDetail.spec_snapshot?.contract_months,
                                  ts: Date.now(),
                                });
                                showToast(`Loaded $${Number(d.quoted_usd_hr).toFixed(2)}/hr into Brokerage Desk`, 'success');
                              }}
                              className="inline-flex items-center gap-1 rounded border border-emerald-300 bg-emerald-50 px-2 py-1 text-[10px] font-medium text-emerald-800 hover:bg-emerald-100 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
                            >
                              <Briefcase className="h-3 w-3" />
                              <span>Brokerage</span>
                            </button>
                          )}
                        </div>
                        {d.link_state === 'open' && (
                          <div className="mt-1 text-[10px] text-muted">Link works until {formatDate(d.expires_at)}</div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              {/* Record Pilot Form */}
              <form
                onSubmit={handleRecordBenchmark}
                className="rounded-lg border border-hairline bg-obsidian/80 p-3.5 space-y-2.5 text-xs"
              >
                <div className="flex items-center gap-1.5 font-semibold text-ivory">
                  <Gauge className="h-4 w-4 text-champagne" />
                  Log 24-Hr Proof-of-Goodput Benchmark
                </div>
                <select
                  value={benchForm.provider_id}
                  onChange={(e) => setBenchForm({ ...benchForm, provider_id: e.target.value })}
                  className="h-8 w-full rounded border border-hairline bg-panel px-2 text-xs text-ivory"
                >
                  {rfqDetail.dispatches.map((d) => (
                    <option key={d.dispatch_id} value={d.provider_id}>
                      {d.provider_name} ({d.facility_id})
                    </option>
                  ))}
                </select>
                <div className="grid grid-cols-3 gap-2">
                  <label className="space-y-1">
                    <span className="text-[10px] text-muted">NCCL GB/s</span>
                    <input
                      type="number"
                      step="0.1"
                      className="h-8 w-full rounded border border-hairline bg-panel px-2 font-mono text-ivory"
                      value={benchForm.nccl_busbw_gbps}
                      onChange={(e) => setBenchForm({ ...benchForm, nccl_busbw_gbps: e.target.value })}
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[10px] text-muted">Tokens/sec</span>
                    <input
                      type="number"
                      step="1"
                      className="h-8 w-full rounded border border-hairline bg-panel px-2 font-mono text-ivory"
                      value={benchForm.tokens_per_sec}
                      onChange={(e) => setBenchForm({ ...benchForm, tokens_per_sec: e.target.value })}
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-[10px] text-muted">Storage GB/s</span>
                    <input
                      type="number"
                      step="0.1"
                      className="h-8 w-full rounded border border-hairline bg-panel px-2 font-mono text-ivory"
                      value={benchForm.storage_read_gbps}
                      onChange={(e) => setBenchForm({ ...benchForm, storage_read_gbps: e.target.value })}
                    />
                  </label>
                </div>
                <div className="flex items-center justify-between">
                  <label className="flex items-center gap-1.5 text-[11px] text-muted">
                    <input
                      type="checkbox"
                      checked={benchForm.thermal_throttle_detected}
                      onChange={(e) => setBenchForm({ ...benchForm, thermal_throttle_detected: e.target.checked })}
                      className="accent-amber-500"
                    />
                    Thermal Throttle Detected
                  </label>
                  <button
                    type="submit"
                    className="rounded-md bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-obsidian hover:bg-emerald-400"
                  >
                    Record Pilot Result
                  </button>
                </div>
              </form>

              {/* Logged Benchmarks */}
              <div className="space-y-2">
                {rfqDetail.benchmarks.length === 0 ? (
                  <div className="rounded-lg border border-hairline bg-obsidian/60 p-6 text-center text-xs text-muted">
                    No Proof-of-Goodput pilot runs recorded yet for {rfqDetail.anonymized_code}.
                  </div>
                ) : (
                  rfqDetail.benchmarks.map((b) => (
                    <div
                      key={b.benchmark_id}
                      className="rounded-lg border border-hairline bg-obsidian/80 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between">
                        <span className="flex items-center gap-1.5 font-semibold text-ivory">
                          <Activity className="h-3.5 w-3.5 text-emerald-700 dark:text-emerald-400" />
                          {b.provider_id}
                        </span>
                        <span
                          className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                            b.thermal_throttle_detected
                              ? 'bg-amber-100 text-amber-900 dark:bg-amber-500/20 dark:text-amber-300'
                              : 'bg-emerald-100 text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-300'
                          }`}
                        >
                          {b.thermal_throttle_detected ? 'THROTTLE WARN' : 'THERMAL PASS'}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-3 gap-2 font-mono text-[11px] tabular-nums">
                        <div>
                          <div className="text-[9px] text-muted">NCCL BusBW</div>
                          <div className="text-champagne">{b.nccl_busbw_gbps} GB/s</div>
                        </div>
                        <div>
                          <div className="text-[9px] text-muted">Throughput</div>
                          <div className="text-ivory">{b.tokens_per_sec} tok/s</div>
                        </div>
                        <div>
                          <div className="text-[9px] text-muted">Storage Read</div>
                          <div className="text-ivory">{b.storage_read_gbps} GB/s</div>
                        </div>
                      </div>
                      <div className="mt-1.5 text-[10px] text-muted">Verified by {b.verified_by}</div>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}
        </>
      ) : (
        <div className="rounded-lg border border-dashed border-hairline bg-obsidian/60 p-6 text-center text-xs text-muted">
          Click <strong className="text-champagne">Dispatch Blind RFQ</strong> to generate an anonymized RFQ code and unique tokenized <code className="font-mono">/vendor-quote/:token</code> links for your shortlisted partners.
        </div>
      )}
    </div>
  );
}

export function FairMarketBadge({ evalObj }) {
  const [open, setOpen] = useState(false);
  const [coords, setCoords] = useState({ left: 0, top: 0 });
  const btnRef = useRef(null);
  if (!evalObj) return null;

  const tone =
    evalObj.verdict === 'Strong Deal'
      ? 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300'
      : evalObj.verdict === 'Fair Market'
      ? 'border-blue-300 bg-blue-50 text-blue-800 dark:border-sky-500/40 dark:bg-sky-500/15 dark:text-sky-300'
      : 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/40 dark:bg-red-500/15 dark:text-red-300';

  const sign = evalObj.delta_pct > 0 ? '+' : '';

  const show = () => {
    if (btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      const popH = 210;
      const popW = 288;
      const left = Math.min(Math.max(12, r.left), window.innerWidth - popW - 12);
      const top = r.bottom + popH + 16 > window.innerHeight ? Math.max(12, r.top - popH - 6) : r.bottom + 6;
      setCoords({ left, top });
    }
    setOpen(true);
  };

  return (
    <span
      className="relative inline-flex items-center"
      onMouseEnter={show}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        ref={btnRef}
        type="button"
        onClick={() => (open ? setOpen(false) : show())}
        className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${tone}`}
      >
        <span>{evalObj.verdict}</span>
        <span>
          ({sign}
          {evalObj.delta_pct.toFixed(1)}%)
        </span>
        <Info className="h-2.5 w-2.5 opacity-70" />
      </button>
      {open && (
        <div
          style={{ left: coords.left, top: coords.top }}
          className="fixed z-50 w-72 rounded-xl border border-hairline bg-panel p-3 text-left font-sans text-[11px] font-normal text-ivory shadow-panel"
        >
          <div className="flex items-center justify-between border-b border-hairline pb-1.5">
            <span className="font-semibold">
              {evalObj.gpu_label} · {evalObj.commitment_tier}
            </span>
            <span className="font-mono text-[10px] text-champagne">
              {evalObj.method === 'empirical_plus_ml' ? 'Empirical + ML' : 'ML Ridge'}
            </span>
          </div>
          <div className="mt-2 grid grid-cols-2 gap-1.5 text-[10px]">
            <div className="text-muted">Primary Benchmark</div>
            <div className="text-right font-mono font-semibold text-champagne">
              ${Number(evalObj.benchmark_usd_hr).toFixed(2)}/hr
            </div>
            <div className="text-muted">Empirical Samples</div>
            <div className="text-right font-mono">{evalObj.sample_count}</div>
            {evalObj.p25_usd_hr != null && evalObj.p75_usd_hr != null && (
              <>
                <div className="text-muted">P25 – P75 IQR</div>
                <div className="text-right font-mono">
                  ${Number(evalObj.p25_usd_hr).toFixed(2)} – ${Number(evalObj.p75_usd_hr).toFixed(2)}
                </div>
              </>
            )}
            <div className="text-muted">ML Ridge Estimate</div>
            <div className="text-right font-mono">${Number(evalObj.ml_predicted_usd_hr).toFixed(2)}/hr</div>
            <div className="text-muted">5-Fold CV R² / MAE</div>
            <div className="text-right font-mono">
              {evalObj.model_cv_r2} / ${Number(evalObj.model_cv_mae_usd_hr).toFixed(2)}
            </div>
          </div>
          <div className="mt-2 border-t border-hairline pt-1.5 text-[10px] text-muted leading-snug">
            {evalObj.caveat}
          </div>
        </div>
      )}
    </span>
  );
}
