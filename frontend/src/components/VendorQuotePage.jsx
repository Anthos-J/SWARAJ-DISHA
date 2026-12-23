import React, { useEffect, useState } from 'react';
import { CheckCircle2, Lock, ShieldCheck, Zap } from 'lucide-react';
import { api } from '../api/client';
import { formatInterconnect } from '../utils/formatters';
import PublicFooter from './PublicFooter';

const INTERCONNECT_OPTIONS = ['unverified_confirm_rfq', 'InfiniBand', 'NVLink', 'RoCE / Ethernet'];
const COMMITMENT_OPTIONS = ['3-Year Reserved', '2-Year Reserved', '1-Year Reserved', 'On-Demand / Flexible'];
const numText = (v) => (v != null ? String(v) : '');

export default function VendorQuotePage({ token }) {
  const [rfq, setRfq] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [submitted, setSubmitted] = useState(false);
  const [busy, setBusy] = useState(false);

  // Nothing is prefilled: a value the supplier did not type must never look like a commitment
  const [form, setForm] = useState({
    quoted_usd_hr: '',
    commitment_offered: '',
    handover_weeks: '',
    sla_uptime_pct: '',
    spare_node_pct: '',
    interconnect_confirmed: 'unverified_confirm_rfq',
    vendor_notes: '',
  });

  useEffect(() => {
    let current = true;
    setLoading(true);
    api
      .getVendorRFQ(token)
      .then((data) => {
        if (!current) return;
        setRfq(data);
        if (data.existing_quote) {
          setForm({
            quoted_usd_hr: String(data.existing_quote.quoted_usd_hr),
            commitment_offered: data.existing_quote.commitment_offered || '',
            handover_weeks: numText(data.existing_quote.handover_weeks),
            sla_uptime_pct: numText(data.existing_quote.sla_uptime_pct),
            spare_node_pct: numText(data.existing_quote.spare_node_pct),
            interconnect_confirmed: data.existing_quote.interconnect_confirmed || 'unverified_confirm_rfq',
            vendor_notes: data.existing_quote.vendor_notes || '',
          });
        }
      })
      .catch((err) => current && setError(err.message))
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [token]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.submitVendorQuote(token, {
        quoted_usd_hr: Number(form.quoted_usd_hr),
        commitment_offered: form.commitment_offered,
        handover_weeks: Number(form.handover_weeks),
        sla_uptime_pct: Number(form.sla_uptime_pct),
        spare_node_pct: form.spare_node_pct !== '' ? Number(form.spare_node_pct) : null,
        interconnect_confirmed: form.interconnect_confirmed,
        vendor_notes: form.vendor_notes || null,
      });
      setSubmitted(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-obsidian text-sm text-muted">
        Loading the SWARAJ DISHA quote portal...
      </div>
    );
  }

  if (error && !rfq) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-6 bg-obsidian p-6 text-center">
        <div className="max-w-md rounded-2xl border border-red-500/40 bg-panel p-6">
          <h1 className="font-display text-lg font-semibold text-ivory">RFQ Link Unavailable</h1>
          <p className="mt-2 text-xs text-red-700 dark:text-red-300">{error}</p>
        </div>
        <PublicFooter />
      </div>
    );
  }

  const snap = rfq.spec_snapshot;

  return (
    <div className="min-h-screen bg-obsidian px-4 py-10 text-ivory">
      <div className="mx-auto max-w-2xl space-y-5">
        {/* Brand Header */}
        <div className="flex items-center justify-between border-b border-hairline pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-champagne/40 bg-champagne/15">
              <Zap className="h-5 w-5 text-champagne" />
            </div>
            <div>
              <h1 className="font-display text-xl font-semibold text-ivory">
                SWARAJ DISHA — Supplier Quote Portal
              </h1>
              <p className="font-mono text-xs text-champagne">{rfq.anonymized_code}</p>
            </div>
          </div>
          {rfq.is_confidential ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-[11px] font-medium text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
              <Lock className="h-3 w-3" /> Client Anonymized
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full border border-blue-300 bg-blue-50 px-3 py-1 text-[11px] font-medium text-blue-800 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-300">
              Client Disclosed
            </span>
          )}
        </div>

        {/* Spec Summary */}
        <div className="rounded-2xl border border-hairline bg-panel p-5 space-y-3">
          <div className="text-xs text-muted">
            Invited Supplier: <strong className="text-ivory">{rfq.provider_name}</strong> ({rfq.facility_id})
          </div>
          <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-hairline dark:bg-obsidian dark:text-amber-200">
            End-Client: <strong>{snap.client_label}</strong>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 pt-1">
            <SpecCell label="Cluster" value={`${snap.gpu_count}× ${snap.gpu_label}`} />
            <SpecCell label="Power Envelope" value={`${snap.cluster_power_mw} MW`} />
            <SpecCell label="Contract Term" value={`${snap.contract_months} mo`} />
            <SpecCell label="Target Handover" value={`${snap.timeline_weeks} wks`} />
          </div>
          <div className="space-y-1 text-xs text-muted">
            <div>
              Compliance required:{' '}
              <strong className="text-ivory">{snap.compliance_required?.join(', ') || 'None specified'}</strong>
            </div>
            {snap.residency_country && (
              <div>
                Data residency: <strong className="text-ivory">{snap.residency_country}</strong>
              </div>
            )}
            {snap.supplier_notes && (
              <div className="whitespace-pre-wrap">
                Notes from ESDS: <span className="text-ivory">{snap.supplier_notes}</span>
              </div>
            )}
          </div>
          {snap.mandatory_rfq_checklist?.length > 0 && (
            <div className="pt-2 border-t border-hairline">
              <div className="mb-1.5 flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wider text-champagne">
                <ShieldCheck className="h-3.5 w-3.5" /> Mandatory Technical Confirmations
              </div>
              <ul className="space-y-1 text-[11px] text-muted list-disc pl-4">
                {snap.mandatory_rfq_checklist.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {/* Quote Submission */}
        {submitted ? (
          <div className="rounded-2xl border border-emerald-500/50 bg-emerald-500/10 p-6 text-center space-y-2">
            <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-700 dark:text-emerald-400" />
            <h2 className="font-display text-lg font-semibold text-ivory">
              Binding Quote Submitted
            </h2>
            <p className="text-xs text-emerald-800 dark:text-emerald-200">
              Your quote of <strong className="font-mono">${Number(form.quoted_usd_hr).toFixed(2)}/GPU-hr</strong> ({form.commitment_offered}) is now live inside the ESDS Deal Room.
            </p>
            <p className="text-xs text-muted">You can close this page. Reopen your link to update the quote while the RFQ is open.</p>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="rounded-2xl border border-hairline bg-panel p-5 space-y-4">
            <h2 className="font-display text-base font-semibold text-ivory">
              Submit Binding Commercial &amp; Technical Quote
            </h2>
            {error && (
              <div className="rounded-lg border border-red-300 bg-red-50 p-2.5 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
                {error}
              </div>
            )}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="space-y-1">
                <span className="text-xs text-muted">Binding Rate (USD / GPU-hr)</span>
                <input
                  required
                  type="number"
                  step="0.01"
                  min="0.01"
                  max="500"
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.quoted_usd_hr}
                  onChange={(e) => setForm({ ...form, quoted_usd_hr: e.target.value })}
                />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted">Commitment Offered</span>
                <select
                  required
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.commitment_offered}
                  onChange={(e) => setForm({ ...form, commitment_offered: e.target.value })}
                >
                  <option value="" disabled>Select a commitment</option>
                  {withCurrent(COMMITMENT_OPTIONS, form.commitment_offered).map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted">Handover Lead Time (Weeks)</span>
                <input
                  required
                  type="number"
                  min="0"
                  max="260"
                  step="1"
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.handover_weeks}
                  onChange={(e) => setForm({ ...form, handover_weeks: e.target.value })}
                />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted">Uptime SLA (%)</span>
                <input
                  required
                  type="number"
                  step="any"
                  min="50"
                  max="100"
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.sla_uptime_pct}
                  onChange={(e) => setForm({ ...form, sla_uptime_pct: e.target.value })}
                />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted">Spare Node Ratio (%, optional)</span>
                <input
                  type="number"
                  step="any"
                  min="0"
                  max="50"
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 font-mono text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.spare_node_pct}
                  onChange={(e) => setForm({ ...form, spare_node_pct: e.target.value })}
                />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted">Interconnect Fabric</span>
                <select
                  className="h-10 w-full rounded-lg border border-hairline bg-obsidian px-3 text-sm text-ivory focus:border-champagne/60 focus:outline-none"
                  value={form.interconnect_confirmed}
                  onChange={(e) => setForm({ ...form, interconnect_confirmed: e.target.value })}
                >
                  {withCurrent(INTERCONNECT_OPTIONS, form.interconnect_confirmed).map((ic) => (
                    <option key={ic} value={ic}>{formatInterconnect(ic)}</option>
                  ))}
                </select>
              </label>
            </div>
            <label className="block space-y-1">
              <span className="text-xs text-muted">Commercial / Cooling / Compliance Notes</span>
              <textarea
                rows={3}
                className="w-full rounded-lg border border-hairline bg-obsidian p-3 text-xs text-ivory focus:border-champagne/60 focus:outline-none"
                placeholder="Fabric speed (e.g. NDR 400Gbps), liquid-cooling readiness, dedicated pod location, milestone payment schedule..."
                value={form.vendor_notes}
                onChange={(e) => setForm({ ...form, vendor_notes: e.target.value })}
              />
            </label>
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-ctaBg py-2.5 text-sm font-semibold text-ctaFg hover:opacity-90 disabled:opacity-50 shadow-glow"
            >
              {busy ? 'Submitting...' : 'Submit Binding Quote to ESDS'}
            </button>
          </form>
        )}
        <PublicFooter />
      </div>
    </div>
  );
}

// Keep an earlier free-text answer selectable when a supplier updates a quote
function withCurrent(options, current) {
  return !current || options.includes(current) ? options : [current, ...options];
}

function SpecCell({ label, value }) {
  return (
    <div className="rounded-lg border border-hairline bg-obsidian p-2.5">
      <div className="text-[10px] uppercase text-muted">{label}</div>
      <div className="mt-0.5 font-mono text-xs font-semibold text-champagne">{value}</div>
    </div>
  );
}
