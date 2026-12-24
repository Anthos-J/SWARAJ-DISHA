import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BadgeCheck,
  CheckCircle2,
  ExternalLink,
  MapPin,
  MapPinOff,
  Search,
  ShieldCheck,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { api } from '../api/client';
import Dialog from './Dialog';
import { useAtlas } from '../state/AtlasContext';
import { formatMw, formatRate, getBucketMeta } from '../utils/formatters';
import { FairMarketBadge } from './BlindRFQDealRoom';
import FreshnessAudit from './FreshnessAudit';
import MarketData from './MarketData';
import SystemStatus from './SystemStatus';
import { AuditLogPanel, PeoplePanel } from './AccessAdmin';
import { useAuth } from '../state/AuthContext';

// Explicit user-clickable city presets — NEVER auto-populated on modal open
const CITY_PRESETS = [
  { city: 'Helsinki', country: 'Finland', lat: 60.1699, lng: 24.9384 },
  { city: 'Frankfurt', country: 'Germany', lat: 50.1109, lng: 8.6821 },
  { city: 'London', country: 'United Kingdom', lat: 51.5072, lng: -0.1276 },
  { city: 'Ashburn, VA', country: 'United States', lat: 39.0438, lng: -77.4874 },
  { city: 'Mumbai', country: 'India', lat: 19.076, lng: 72.8777 },
  { city: 'Jakarta', country: 'Indonesia', lat: -6.2088, lng: 106.8456 },
  { city: 'Singapore', country: 'Singapore', lat: 1.3521, lng: 103.8198 },
  { city: 'Tokyo', country: 'Japan', lat: 35.6762, lng: 139.6503 },
];

export default function PartnerAdminQueue() {
  const {
    setActiveView,
    focusFacility,
    refreshPendingSubmissions,
    refreshMap,
    showToast,
  } = useAtlas();

  const { user, isDemo } = useAuth();
  // 'pending' | 'overlays' | 'unmapped' | 'freshness' | 'market' | 'people' | 'audit' | 'status'
  const [subTab, setSubTab] = useState('pending');
  const [submissions, setSubmissions] = useState([]);
  const [overlays, setOverlays] = useState([]);
  const [unmappedData, setUnmappedData] = useState({ providers: [], meta: null });
  const [loading, setLoading] = useState(true);
  const [unmappedSearch, setUnmappedSearch] = useState('');
  const [notesById, setNotesById] = useState({});
  const [busyId, setBusyId] = useState(null);

  // Modal state for promoting an unmapped cloud
  const [promoteTarget, setPromoteTarget] = useState(null);
  const [promoteForm, setPromoteForm] = useState({
    city_or_region: '',
    country: '',
    lat: '',
    lng: '',
    available_gpu_model: 'H200',
    available_gpu_count: '',
    wholesale_usd_hr: '',
    interconnect_confirmed: 'unverified_confirm_rfq',
    handover_weeks: '',
    contact_name: 'ESDS Partner Ops',
    contact_email: 'partners@esds.co.in',
  });

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [subRes, ovlRes, unmRes] = await Promise.all([
        api.listPartnerSubmissions('pending_review'),
        api.listLiveOverlays(),
        api.getProviders({ unmapped_only: 'true', matchable_only: 'true' }),
      ]);
      setSubmissions(subRes.submissions || []);
      setOverlays(ovlRes.overlays || []);
      setUnmappedData(unmRes);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const filteredUnmapped = useMemo(() => {
    const q = unmappedSearch.trim().toLowerCase();
    const list = unmappedData.providers || [];
    if (!q) return list;
    return list.filter((p) =>
      `${p.provider_name} ${p.provider_id} ${p.supply_bucket} ${p.clean_gpu_list || ''}`
        .toLowerCase()
        .includes(q)
    );
  }, [unmappedData.providers, unmappedSearch]);

  const handleApprove = async (subId) => {
    setBusyId(subId);
    try {
      const res = await api.approvePartnerSubmission(subId, notesById[subId] || null);
      showToast(res.message || 'Approved & live on map', 'success');
      await Promise.all([loadAll(), refreshPendingSubmissions(), refreshMap()]);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setBusyId(null);
    }
  };

  const handleReject = async (subId) => {
    setBusyId(subId);
    try {
      await api.rejectPartnerSubmission(subId, notesById[subId] || null);
      showToast(`Rejected submission ${subId}`, 'muted');
      await Promise.all([loadAll(), refreshPendingSubmissions()]);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteOverlay = async (ovl) => {
    setBusyId(ovl.overlay_id);
    try {
      await api.deleteLiveOverlay(ovl.overlay_id);
      showToast(`Rolled back overlay ${ovl.facility_id} (atlas.db untouched)`, 'muted');
      await Promise.all([loadAll(), refreshPendingSubmissions(), refreshMap()]);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setBusyId(null);
    }
  };

  const openPromoteModal = (provider) => {
    setPromoteTarget(provider);
    setPromoteForm({
      city_or_region: '',
      country: '',
      lat: '',
      lng: '',
      available_gpu_model: (provider.clean_gpu_list || '').split(',')[0]?.trim() || 'H200',
      available_gpu_count: '',
      // Never auto-pair provider's global min_clean_usd_hr (may belong to a legacy/spot SKU) with flagship GPU
      wholesale_usd_hr: '',
      interconnect_confirmed: 'unverified_confirm_rfq',
      handover_weeks: '',
      contact_name: 'ESDS Partner Ops',
      contact_email: 'partners@esds.co.in',
    });
  };

  const submitPromote = async (e) => {
    e.preventDefault();
    if (!promoteTarget) return;
    try {
      const res = await api.createPartnerSubmission({
        submission_type: 'map_unmapped_provider',
        provider_id: promoteTarget.provider_id,
        provider_name: promoteTarget.provider_name,
        site_name: `${promoteTarget.provider_name} — ${promoteForm.city_or_region}`,
        country: promoteForm.country,
        city_or_region: promoteForm.city_or_region,
        lat: Number(promoteForm.lat),
        lng: Number(promoteForm.lng),
        available_gpu_model: promoteForm.available_gpu_model,
        available_gpu_count: Number(promoteForm.available_gpu_count),
        wholesale_usd_hr: promoteForm.wholesale_usd_hr !== '' ? Number(promoteForm.wholesale_usd_hr) : null,
        interconnect_confirmed: promoteForm.interconnect_confirmed,
        handover_weeks: promoteForm.handover_weeks !== '' ? Number(promoteForm.handover_weeks) : null,
        contact_name: promoteForm.contact_name,
        contact_email: promoteForm.contact_email,
      });
      showToast(`Queued ${res.submission.submission_id} for approval`, 'success');
      setPromoteTarget(null);
      setSubTab('pending');
      await Promise.all([loadAll(), refreshPendingSubmissions()]);
    } catch (err) {
      showToast(err.message, 'warn');
    }
  };

  const canSubmitPromote =
    promoteForm.city_or_region.trim() !== '' &&
    promoteForm.country.trim() !== '' &&
    promoteForm.lat !== '' &&
    promoteForm.lng !== '';

  return (
    <div className="flex h-full flex-col overflow-hidden bg-obsidian p-4 lg:p-6">
      {/* Header */}
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="font-display text-2xl font-semibold text-ivory">
              Partner Ops &amp; Live Overlay Queue
            </h1>
            {isDemo && (
              <span className="rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 font-mono text-[10px] font-semibold text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300">
                Internal Demo Mode (ESDS Ops Review)
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-muted">
            Review partner-submitted live capacity before publishing · Overlays never mutate base atlas.db
          </p>
        </div>

        <a
          href="/partner-claim" target="_blank" rel="noreferrer"
          className="inline-flex items-center gap-1.5 rounded-lg bg-ctaBg px-3.5 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover transition-colors"
        >
          <BadgeCheck className="h-3.5 w-3.5" />
          Open Partner Claim Form
        </a>
      </div>

      {/* Sub-tabs */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <TabBtn
          active={subTab === 'pending'}
          onClick={() => setSubTab('pending')}
          label="Pending Review"
          count={submissions.length}
          tone="amber"
        />
        <TabBtn
          active={subTab === 'overlays'}
          onClick={() => setSubTab('overlays')}
          label="Active Live Overlays"
          count={overlays.length}
          tone="emerald"
        />
        <TabBtn
          active={subTab === 'unmapped'}
          onClick={() => setSubTab('unmapped')}
          label={`Unmapped Cloud Queue (${unmappedData.providers?.length ?? 72} matchable / ${unmappedData.meta?.total_unmapped ?? 91} total)`}
        />
        <TabBtn active={subTab === 'freshness'} onClick={() => setSubTab('freshness')} label="Freshness Audit" />
        <TabBtn active={subTab === 'market'} onClick={() => setSubTab('market')} label="Market Data" />
        {!isDemo && <TabBtn active={subTab === 'people'} onClick={() => setSubTab('people')} label="People" />}
        <TabBtn active={subTab === 'audit'} onClick={() => setSubTab('audit')} label="Audit Log" />
        <TabBtn active={subTab === 'status'} onClick={() => setSubTab('status')} label="System Status" />
      </div>

      {/* Body */}
      <div className="flex-1 overflow-auto">
        {subTab === 'freshness' ? (
          <FreshnessAudit />
        ) : subTab === 'status' ? (
          <SystemStatus />
        ) : subTab === 'market' ? (
          <MarketData />
        ) : subTab === 'people' ? (
          <PeoplePanel />
        ) : subTab === 'audit' ? (
          <AuditLogPanel />
        ) : loading ? (
          <div className="py-12 text-center text-xs text-muted">Loading partner operations queue...</div>
        ) : subTab === 'pending' ? (
          submissions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-hairline bg-panel p-10 text-center text-xs text-muted">
              No submissions pending review. Partners can submit live capacity via{' '}
              <a href="/partner-claim" target="_blank" rel="noreferrer" className="text-champagne underline">
                /partner-claim
              </a>{' '}
              or click <strong className="text-ivory">Attach City &amp; Promote</strong> inside the Unmapped Cloud Queue.
            </div>
          ) : (
            <div className="space-y-3">
              {submissions.map((s) => {
                const snap = s.existing_snapshot;
                const lastApproval = s.approvals.length + 1 >= s.approvals_required;
                const blocked = isDemo
                  ? null
                  : s.submitted_by === user.user_id
                  ? 'You submitted this, so someone else must approve it.'
                  : s.approvals.some((a) => a.approver_id === user.user_id)
                  ? 'You approved this. A second person must approve it too.'
                  : null;
                return (
                  <div
                    key={s.submission_id}
                    className="rounded-xl border border-hairline bg-panel p-4 space-y-3 shadow-sm"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="rounded border border-amber-300 bg-amber-50 px-2 py-0.5 font-mono text-[10px] font-semibold uppercase text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/15 dark:text-amber-300">
                            {s.submission_type.replace(/_/g, ' ')}
                          </span>
                          <span className="font-mono text-[10px] text-muted">{s.submission_id}</span>
                          {s.facility_id && (
                            <span className="font-mono text-[10px] text-champagne">{s.facility_id}</span>
                          )}
                          {s.provider_id && (
                            <span className="font-mono text-[10px] text-muted">{s.provider_id}</span>
                          )}
                          <span className={`rounded border px-1.5 py-0.5 text-[10px] ${getBucketMeta(s.supply_bucket).bgClass}`}>
                            {getBucketMeta(s.supply_bucket).short}
                          </span>
                        </div>
                        <h3 className="mt-1 font-display text-base font-semibold text-ivory">
                          {s.provider_name} — {s.site_name}
                        </h3>
                        <div className="text-xs text-muted">
                          {s.city_or_region}, {s.country} ({Number(s.lat).toFixed(4)}, {Number(s.lng).toFixed(4)}) · Contact:{' '}
                          <span className="text-ivory">{s.contact_name}</span> ({s.contact_email})
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        {s.fair_price_eval && <FairMarketBadge evalObj={s.fair_price_eval} />}
                        {s.evidence_url && (
                          <a
                            href={s.evidence_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 rounded border border-hairline bg-obsidian px-2 py-1 text-[10px] text-champagne hover:border-champagne/60"
                          >
                            Evidence <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    </div>

                    {/* Side-by-side Diff vs base atlas.db */}
                    <div className="grid grid-cols-2 gap-2 rounded-lg border border-hairline bg-obsidian p-3 text-xs sm:grid-cols-5">
                      <DiffCell
                        label="Live Capacity"
                        before={snap?.gpu_models ? `${String(snap.gpu_models).slice(0, 18)}…` : 'Unverified'}
                        after={`${s.available_gpu_count}× ${s.available_gpu_model}`}
                      />
                      <DiffCell
                        label="Wholesale Rate"
                        before={snap?.min_clean_usd_hr != null ? formatRate(snap.min_clean_usd_hr) : 'Enterprise Quote'}
                        after={s.wholesale_usd_hr != null ? formatRate(s.wholesale_usd_hr) : 'Not Quoted'}
                      />
                      <DiffCell
                        label="Energized MW"
                        before={snap?.energized_mw != null ? formatMw(snap.energized_mw) : 'Undisclosed'}
                        after={s.energized_mw_live != null ? formatMw(s.energized_mw_live) : 'Keep Base'}
                      />
                      <DiffCell
                        label="Interconnect"
                        before={snap?.fabric_and_storage ? String(snap.fabric_and_storage).slice(0, 18) : 'Unverified'}
                        after={s.interconnect_confirmed === 'unverified_confirm_rfq' ? 'Confirm via RFQ' : s.interconnect_confirmed}
                      />
                      <DiffCell
                        label="Handover SLA"
                        before={snap?.status || (snap?.has_map_pin === 0 ? 'No Map Pin' : 'Base Atlas')}
                        after={s.handover_weeks != null ? `${s.handover_weeks} wks` : 'TBD'}
                      />
                    </div>

                    {!isDemo && (s.approvals.length > 0 || blocked) && (
                      <p className="text-xs text-muted">
                        {s.approvals.length > 0 &&
                          `Approved by ${s.approvals.map((a) => a.approver_name).join(', ')} (${s.approvals.length} of ${s.approvals_required}). `}
                        {blocked}
                      </p>
                    )}

                    {/* Reviewer Controls */}
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <input
                        type="text"
                        placeholder="Optional ESDS Ops reviewer note…"
                        value={notesById[s.submission_id] || ''}
                        onChange={(e) => setNotesById((prev) => ({ ...prev, [s.submission_id]: e.target.value }))}
                        className="h-9 flex-1 min-w-[200px] rounded-lg border border-hairline bg-obsidian px-3 text-xs text-ivory placeholder:text-muted"
                      />
                      <div className="flex items-center gap-2">
                        <button
                          disabled={busyId === s.submission_id}
                          onClick={() => handleReject(s.submission_id)}
                          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-red-300 bg-red-50 px-3 text-xs font-semibold text-red-800 hover:bg-red-100 disabled:opacity-50 dark:border-red-500/40 dark:bg-red-500/15 dark:text-red-300"
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          Reject
                        </button>
                        <button
                          disabled={busyId === s.submission_id || blocked != null}
                          onClick={() => handleApprove(s.submission_id)}
                          className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {lastApproval ? 'Approve & Go Live' : `Approve (1 of ${s.approvals_required})`}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )
        ) : subTab === 'overlays' ? (
          overlays.length === 0 ? (
            <div className="rounded-xl border border-dashed border-hairline bg-panel p-10 text-center text-xs text-muted">
              No active live overlays yet. Approve a submission from Pending Review to publish live verified capacity.
            </div>
          ) : (
            <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
              <table className="w-full min-w-[860px] text-left text-xs">
                <thead className="border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
                  <tr>
                    <th className="px-3 py-2.5">Facility / Provider</th>
                    <th className="px-3 py-2.5">Bucket</th>
                    <th className="px-3 py-2.5">Location</th>
                    <th className="px-3 py-2.5">Live Block</th>
                    <th className="px-3 py-2.5">Wholesale Rate</th>
                    <th className="px-3 py-2.5">Interconnect</th>
                    <th className="px-3 py-2.5">Approved</th>
                    <th className="px-3 py-2.5">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline/70">
                  {overlays.map((o) => (
                    <tr key={o.overlay_id} className="hover:bg-elevated/40">
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                          <span className="font-semibold text-ivory">{o.site_name}</span>
                        </div>
                        <div className="font-mono text-[10px] text-muted">
                          {o.facility_id} · {o.provider_id}
                        </div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={`rounded border px-1.5 py-0.5 text-[10px] ${getBucketMeta(o.supply_bucket).bgClass}`}>
                          {getBucketMeta(o.supply_bucket).short}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-muted">
                        {o.city_or_region}, {o.country}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-ivory">
                        {o.available_gpu_count}× {o.available_gpu_model}
                        {o.handover_weeks != null && (
                          <div className="text-[10px] text-muted">{o.handover_weeks} wks handover</div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-champagne">
                        {o.wholesale_usd_hr != null ? formatRate(o.wholesale_usd_hr) : 'RFQ Quote'}
                      </td>
                      <td className="px-3 py-2.5 text-ivory">
                        {o.interconnect_confirmed === 'unverified_confirm_rfq' ? 'Confirm via RFQ' : o.interconnect_confirmed}
                      </td>
                      <td className="px-3 py-2.5 font-mono text-[10px] text-muted">
                        {String(o.approved_at || '').slice(0, 10)}
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="flex items-center gap-1.5">
                          <button
                            onClick={() => {
                              focusFacility(o.facility_id, [Number(o.lng), Number(o.lat)], 6.0);
                              setActiveView('map');
                            }}
                            className="inline-flex items-center gap-1 rounded border border-emerald-300 bg-emerald-50 px-2 py-1 text-[10px] font-medium text-emerald-800 hover:bg-emerald-100 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-300"
                          >
                            <MapPin className="h-3 w-3" />
                            Jump to Map
                          </button>
                          <button
                            disabled={busyId === o.overlay_id}
                            onClick={() => handleDeleteOverlay(o)}
                            className="inline-flex items-center gap-1 rounded border border-red-300 bg-red-50 px-2 py-1 text-[10px] font-medium text-red-800 hover:bg-red-100 disabled:opacity-50 dark:border-red-500/40 dark:bg-red-500/15 dark:text-red-300"
                          >
                            <Trash2 className="h-3 w-3" />
                            Remove
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : (
          <div className="space-y-3">
            <div className="relative max-w-md">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-muted" />
              <input
                type="text"
                value={unmappedSearch}
                onChange={(e) => setUnmappedSearch(e.target.value)}
                placeholder="Search unmapped matchable clouds (e.g. Verda, Indosat)..."
                className="h-9 w-full rounded-lg border border-hairline bg-panel pl-9 pr-3 text-xs text-ivory placeholder:text-muted"
              />
            </div>

            <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
              <table className="w-full min-w-[780px] text-left text-xs">
                <thead className="border-b border-hairline bg-elevated text-[10px] uppercase tracking-wider text-muted">
                  <tr>
                    <th className="px-3 py-2.5">Provider</th>
                    <th className="px-3 py-2.5">Canonical Bucket</th>
                    <th className="px-3 py-2.5">Clean Rows</th>
                    <th className="px-3 py-2.5">Min Clean Rate</th>
                    <th className="px-3 py-2.5">Priced GPUs</th>
                    <th className="px-3 py-2.5 text-right">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline/70">
                  {filteredUnmapped.map((p) => (
                    <tr key={p.provider_id} className="hover:bg-elevated/40">
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-ivory">{p.provider_name}</div>
                        <div className="font-mono text-[10px] text-muted">{p.provider_id}</div>
                      </td>
                      <td className="px-3 py-2.5">
                        <span className={`rounded border px-2 py-0.5 text-[10px] ${getBucketMeta(p.supply_bucket).bgClass}`}>
                          {getBucketMeta(p.supply_bucket).label}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-ivory">{p.verified_clean_count}</td>
                      <td className="px-3 py-2.5 font-mono text-champagne">{formatRate(p.min_clean_usd_hr)}</td>
                      <td className="px-3 py-2.5 font-mono text-[10px] text-muted max-w-[240px] truncate">
                        {p.clean_gpu_list || '—'}
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <button
                          onClick={() => openPromoteModal(p)}
                          className="inline-flex items-center gap-1 rounded-lg bg-ctaBg px-2.5 py-1.5 text-[11px] font-semibold text-ctaFg hover:bg-ctaHover"
                        >
                          <MapPinOff className="h-3 w-3" />
                          Attach City &amp; Promote
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Attach City & Promote Modal (No auto-fake coords!) */}
      {promoteTarget && (
        <Dialog labelledBy="promote-title" onClose={() => setPromoteTarget(null)} className="max-w-lg">
          <form
            onSubmit={submitPromote}
            className="max-h-[90vh] space-y-4 overflow-y-auto p-5"
          >
            <div className="flex items-start justify-between">
              <div>
                <h2 id="promote-title" className="font-display text-base font-semibold text-ivory">
                  Attach City &amp; Promote — {promoteTarget.provider_name}
                </h2>
                <p className="text-[11px] text-muted">
                  {promoteTarget.provider_id} · Canonical bucket preserved:{' '}
                  <strong className="text-ivory">{promoteTarget.supply_bucket}</strong>
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPromoteTarget(null)}
                aria-label="Close"
                className="rounded p-1 text-muted hover:text-ivory"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-1.5">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                Quick-Fill Verified City Coordinates (Click to choose)
              </div>
              <div className="flex flex-wrap gap-1.5">
                {CITY_PRESETS.map((c) => (
                  <button
                    key={c.city}
                    type="button"
                    onClick={() =>
                      setPromoteForm((f) => ({
                        ...f,
                        city_or_region: c.city,
                        country: c.country,
                        lat: String(c.lat),
                        lng: String(c.lng),
                      }))
                    }
                    className="rounded border border-hairline bg-obsidian px-2 py-1 text-[10px] text-ivory hover:border-champagne/60"
                  >
                    {c.city}
                  </button>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <span className="text-[10px] text-muted">City / Region *</span>
                <input
                  required
                  value={promoteForm.city_or_region}
                  onChange={(e) => setPromoteForm({ ...promoteForm, city_or_region: e.target.value })}
                  className={modalInput}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">Country *</span>
                <input
                  required
                  value={promoteForm.country}
                  onChange={(e) => setPromoteForm({ ...promoteForm, country: e.target.value })}
                  className={modalInput}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">Latitude *</span>
                <input
                  required
                  type="number"
                  step="any"
                  min="-90"
                  max="90"
                  value={promoteForm.lat}
                  onChange={(e) => setPromoteForm({ ...promoteForm, lat: e.target.value })}
                  className={`${modalInput} font-mono`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">Longitude *</span>
                <input
                  required
                  type="number"
                  step="any"
                  min="-180"
                  max="180"
                  value={promoteForm.lng}
                  onChange={(e) => setPromoteForm({ ...promoteForm, lng: e.target.value })}
                  className={`${modalInput} font-mono`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">Available GPU Model</span>
                <input
                  required
                  value={promoteForm.available_gpu_model}
                  onChange={(e) => setPromoteForm({ ...promoteForm, available_gpu_model: e.target.value })}
                  className={`${modalInput} font-mono`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">GPU Count</span>
                <input
                  required
                  type="number"
                  min="1"
                  value={promoteForm.available_gpu_count}
                  onChange={(e) => setPromoteForm({ ...promoteForm, available_gpu_count: e.target.value })}
                  className={`${modalInput} font-mono`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted">Handover Weeks (blank = confirm via RFQ)</span>
                <input
                  type="number"
                  min="0"
                  max="260"
                  value={promoteForm.handover_weeks}
                  onChange={(e) => setPromoteForm({ ...promoteForm, handover_weeks: e.target.value })}
                  className={`${modalInput} font-mono`}
                />
              </label>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setPromoteTarget(null)}
                className="rounded-lg border border-hairline px-3 py-2 text-xs text-muted hover:text-ivory"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={!canSubmitPromote}
                className="rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-40"
              >
                Queue for Approval
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  );
}

const modalInput =
  'h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 text-xs text-ivory focus:border-champagne/60 focus:outline-none';

function TabBtn({ active, onClick, label, count, tone = 'default' }) {
  return (
    <button
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
        active
          ? 'border-champagne/50 bg-champagne/15 text-champagne'
          : 'border-hairline bg-panel text-muted hover:text-ivory'
      }`}
    >
      <span>{label}</span>
      {count !== undefined && (
        <span
          className={`rounded px-1.5 py-0.2 font-mono text-[10px] font-semibold tabular-nums ${
            tone === 'amber' && count > 0
              ? 'bg-amber-100 text-amber-900 dark:bg-amber-500/20 dark:text-amber-300'
              : tone === 'emerald' && count > 0
              ? 'bg-emerald-100 text-emerald-900 dark:bg-emerald-500/20 dark:text-emerald-300'
              : 'bg-obsidian text-muted'
          }`}
        >
          {count}
        </span>
      )}
    </button>
  );
}

function DiffCell({ label, before, after }) {
  return (
    <div>
      <div className="text-[9px] uppercase tracking-wider text-muted">{label}</div>
      <div className="truncate text-[10px] text-muted line-through decoration-muted/60">{before}</div>
      <div className="truncate font-mono text-[11px] font-semibold text-emerald-700 dark:text-emerald-400">
        {after}
      </div>
    </div>
  );
}
