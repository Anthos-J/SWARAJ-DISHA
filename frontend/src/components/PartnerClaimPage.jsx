import React, { useEffect, useState } from 'react';
import { BadgeCheck, CheckCircle2, Info, MapPin, ShieldCheck, Zap } from 'lucide-react';
import { api } from '../api/client';
import { useAuth } from '../state/AuthContext';
import PortalPage from './PortalPage';
import PublicFooter from './PublicFooter';

const GPU_OPTIONS = [
  'B300',
  'GB300',
  'B200',
  'GB200',
  'H200',
  'H100 SXM',
  'H100 PCIe / NVL',
  'MI355X',
  'MI350X',
  'MI325X',
  'MI300X',
  'A100 80GB',
  'L40S',
];

const COMMITMENT_OPTIONS = [
  { value: 'reserved_3yr_plus', label: '3-Year+ Reserved' },
  { value: 'reserved_2yr', label: '2-Year Reserved' },
  { value: 'reserved_1yr', label: '1-Year Reserved' },
  { value: 'reserved_short', label: 'Short-Term Reserved' },
  { value: 'on_demand', label: 'On-Demand / Flexible' },
  { value: 'spot', label: 'Spot / Preemptible' },
];

const INTERCONNECT_OPTIONS = [
  'unverified_confirm_rfq',
  'InfiniBand',
  'NVLink',
  'RoCE / Ethernet',
];

export default function PartnerClaimPage() {
  const auth = useAuth();
  if (!auth.isOps && !auth.isPartner) {
    return (
      <PortalPage title="Partner Capacity Onboarding" auth={auth}>
        <p className="text-sm text-muted">Only partners and ESDS Ops can submit capacity.</p>
      </PortalPage>
    );
  }
  return <ClaimForm />;
}

function ClaimForm() {
  const { user, isDemo, isStaff } = useAuth();
  // A signed-in partner works only with their own provider, which the server supplies
  const [mine, setMine] = useState(null);
  const params = new URLSearchParams(typeof window !== 'undefined' ? window.location.search : '');
  const preFacilityId = params.get('facility_id') || '';
  const preProviderId = params.get('provider_id') || '';

  const initialType = preFacilityId
    ? 'claim_existing_pin'
    : preProviderId
    ? 'map_unmapped_provider'
    : 'new_facility';

  const [submissionType, setSubmissionType] = useState(initialType);
  const [form, setForm] = useState({
    facility_id: preFacilityId,
    provider_id: preProviderId,
    provider_name: '',
    site_name: '',
    supply_bucket: 'neocloud',
    country: '',
    city_or_region: '',
    lat: '',
    lng: '',
    // Capacity facts start blank so an untouched form can never confirm anything
    available_gpu_model: '',
    available_gpu_count: '',
    wholesale_usd_hr: '',
    commitment_offered: '',
    handover_weeks: '',
    interconnect_confirmed: 'unverified_confirm_rfq',
    energized_mw_live: '',
    cooling_type: '',
    compliance_notes: '',
    contact_name: isDemo ? '' : user.name,
    contact_email: isDemo ? '' : user.email || '',
    evidence_url: '',
  });

  const [liveEval, setLiveEval] = useState(null);
  const [evalLoading, setEvalLoading] = useState(false);
  const [prefillNote, setPrefillNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [receipt, setReceipt] = useState(null);

  const pickOwnSite = (site, provider) =>
    setForm((prev) => ({
      ...prev,
      facility_id: site.facility_id,
      provider_id: provider.provider_id,
      provider_name: provider.provider_name || '',
      site_name: site.site_name || '',
      supply_bucket: site.supply_bucket || 'neocloud',
      country: site.country || '',
      city_or_region: site.city_or_region || '',
      lat: String(site.lat),
      lng: String(site.lng),
    }));

  useEffect(() => {
    if (isStaff) return;
    api
      .getMyProvider()
      .then((res) => {
        setMine(res);
        const site = res.sites.find((s) => s.facility_id === preFacilityId) || res.sites[0];
        if (site) {
          setSubmissionType('claim_existing_pin');
          pickOwnSite(site, res);
        } else {
          setSubmissionType(res.provider_id ? 'map_unmapped_provider' : 'new_facility');
          setForm((prev) => ({
            ...prev,
            facility_id: '',
            provider_id: res.provider_id || '',
            provider_name: res.provider_name || '',
          }));
        }
      })
      .catch((err) => setError(err.message));
  }, [isStaff, preFacilityId]);

  const allowedTypes = isStaff
    ? ['claim_existing_pin', 'map_unmapped_provider', 'new_facility']
    : mine?.sites.length
    ? ['claim_existing_pin', 'new_facility']
    : mine?.provider_id
    ? ['map_unmapped_provider', 'new_facility']
    : ['new_facility'];

  // Pre-fill context when arriving from Facility Dossier or Pricing Directory
  useEffect(() => {
    if (!isStaff) return;
    if (preFacilityId) {
      api
        .getFacility(preFacilityId)
        .then((dos) => {
          const f = dos.facility;
          setForm((prev) => ({
            ...prev,
            facility_id: f.facility_id,
            provider_id: f.provider_id,
            provider_name: f.provider_name || '',
            site_name: f.site_name || '',
            supply_bucket: f.supply_bucket || 'neocloud',
            country: f.country || '',
            city_or_region: f.city_or_region || '',
            lat: f.lat != null ? String(f.lat) : '',
            lng: f.lng != null ? String(f.lng) : '',
          }));
          setPrefillNote(`Pre-filled from verified atlas pin ${f.facility_id} (${f.provider_name}).`);
        })
        .catch(() => {});
    } else if (preProviderId) {
      api
        .getProviders({ search: preProviderId })
        .then((res) => {
          const p = (res.providers || []).find((x) => x.provider_id === preProviderId);
          if (p) {
            setForm((prev) => ({
              ...prev,
              provider_id: p.provider_id,
              provider_name: p.provider_name || '',
              site_name: `${p.provider_name} — Primary GPU Hub`,
              supply_bucket: p.supply_bucket || 'neocloud',
            }));
            setPrefillNote(
              `Pre-filled unmapped provider ${p.provider_id} (${p.provider_name} · ${p.supply_bucket}). Enter exact verified site coordinates.`
            );
          }
        })
        .catch(() => {});
    }
  }, [isStaff, preFacilityId, preProviderId]);

  // 300ms debounced price verdict. The server sends no benchmark figures to suppliers.
  useEffect(() => {
    const rate = Number(form.wholesale_usd_hr);
    setLiveEval(null);
    if (
      !form.wholesale_usd_hr ||
      !Number.isFinite(rate) ||
      rate <= 0 ||
      !form.available_gpu_model ||
      !form.commitment_offered
    ) {
      return undefined;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      setEvalLoading(true);
      api
        .checkPartnerPrice({
          gpu_label: form.available_gpu_model,
          commitment_tier: form.commitment_offered,
          quoted_usd_hr: rate,
          interconnect: form.interconnect_confirmed,
          supply_bucket: form.supply_bucket || 'neocloud',
        })
        .then((res) => {
          if (!cancelled) setLiveEval(res);
        })
        .catch(() => {})
        .finally(() => {
          if (!cancelled) setEvalLoading(false);
        });
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    form.wholesale_usd_hr,
    form.available_gpu_model,
    form.commitment_offered,
    form.interconnect_confirmed,
    form.supply_bucket,
  ]);

  const setField = (k, v) => setForm((prev) => ({ ...prev, [k]: v }));

  const handleSubmit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const payload = {
        submission_type: submissionType,
        facility_id: submissionType === 'claim_existing_pin' ? form.facility_id.trim() || null : null,
        provider_id: submissionType === 'map_unmapped_provider' ? form.provider_id.trim() || null : form.provider_id.trim() || null,
        provider_name: form.provider_name.trim() || null,
        site_name: form.site_name.trim() || null,
        supply_bucket: form.supply_bucket,
        country: form.country.trim() || null,
        city_or_region: form.city_or_region.trim() || null,
        lat: form.lat !== '' ? Number(form.lat) : null,
        lng: form.lng !== '' ? Number(form.lng) : null,
        available_gpu_model: form.available_gpu_model,
        available_gpu_count: Number(form.available_gpu_count),
        wholesale_usd_hr: form.wholesale_usd_hr !== '' ? Number(form.wholesale_usd_hr) : null,
        commitment_offered: form.commitment_offered,
        handover_weeks: form.handover_weeks !== '' ? Number(form.handover_weeks) : null,
        interconnect_confirmed: form.interconnect_confirmed,
        energized_mw_live: form.energized_mw_live !== '' ? Number(form.energized_mw_live) : null,
        cooling_type: form.cooling_type.trim() || null,
        compliance_notes: form.compliance_notes.trim() || null,
        contact_name: form.contact_name.trim(),
        contact_email: form.contact_email.trim(),
        evidence_url: form.evidence_url.trim() || null,
      };
      const res = await api.createPartnerSubmission(payload);
      setReceipt(res);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const verdictTone =
    liveEval?.verdict === 'Strong Deal'
      ? 'border-emerald-300 bg-emerald-50 text-emerald-900 dark:border-emerald-500/40 dark:bg-emerald-500/15 dark:text-emerald-200'
      : liveEval?.verdict === 'Fair Market'
      ? 'border-blue-300 bg-blue-50 text-blue-900 dark:border-sky-500/40 dark:bg-sky-500/15 dark:text-sky-200'
      : 'border-amber-300 bg-amber-50 text-amber-900 dark:border-red-500/40 dark:bg-red-500/15 dark:text-red-200';

  return (
    <div className="min-h-screen bg-obsidian px-4 py-8 text-ivory">
      <div className="mx-auto max-w-3xl space-y-5">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-champagne/40 bg-champagne/10">
              <Zap className="h-5 w-5 text-champagne" />
            </div>
            <div>
              <h1 className="font-display text-xl font-semibold text-ivory">
                SWARAJ DISHA — Partner Capacity Onboarding
              </h1>
              <p className="text-xs text-muted">
                Submit live GPU availability, wholesale pricing &amp; verified coordinates to claim your pin on the ESDS Global AI Factory Atlas
              </p>
            </div>
          </div>
        </div>

        {receipt ? (
          <div className="rounded-2xl border border-emerald-300 bg-panel p-8 text-center space-y-3 dark:border-emerald-500/50">
            <CheckCircle2 className="mx-auto h-11 w-11 text-emerald-600 dark:text-emerald-400" />
            <h2 className="font-display text-xl font-semibold text-ivory">
              Submission Received for Verification
            </h2>
            <div className="inline-block rounded-lg border border-hairline bg-obsidian px-3 py-1 font-mono text-xs text-champagne">
              Submission ID: {receipt.submission.submission_id}
            </div>
            <p className="mx-auto max-w-md text-xs text-muted">
              Queued for ESDS Ops verification — will go live on the atlas upon approval.
            </p>
            {receipt.fair_price_eval && (
              <div className="mx-auto max-w-sm rounded-lg border border-hairline bg-obsidian p-3 text-xs">
                Initial price check:{' '}
                <strong className="text-champagne">{receipt.fair_price_eval.verdict}</strong>
              </div>
            )}
            <div className="flex justify-center gap-2 pt-2">
              <button
                onClick={() => {
                  setReceipt(null);
                  setError(null);
                }}
                className="rounded-lg border border-hairline bg-obsidian px-4 py-2 text-xs text-ivory hover:border-champagne/60"
              >
                Submit Another Facility
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="rounded-2xl border border-hairline bg-panel p-5 space-y-5 shadow-sm">
            {/* Submission Type Selector */}
            <div className="space-y-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">
                Submission Type
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                {[
                  { id: 'claim_existing_pin', title: 'Claim Existing Facility', desc: 'Attach live GPUs & rate card' },
                  { id: 'map_unmapped_provider', title: 'Map Unmapped Cloud', desc: 'Pin one of the 91 AmCompute clouds' },
                  { id: 'new_facility', title: 'Register New AI Factory', desc: 'Add a brand-new provider / campus' },
                ].filter((opt) => allowedTypes.includes(opt.id)).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setSubmissionType(opt.id)}
                    className={`rounded-xl border p-3 text-left transition-colors ${
                      submissionType === opt.id
                        ? 'border-champagne bg-champagne/10'
                        : 'border-hairline bg-obsidian/60 hover:bg-elevated/60'
                    }`}
                  >
                    <div className="text-xs font-semibold text-ivory">{opt.title}</div>
                    <div className="mt-0.5 text-[10px] text-muted">{opt.desc}</div>
                  </button>
                ))}
              </div>
            </div>

            {!isStaff && mine && !mine.provider_id && (
              <p className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
                Your account is not linked to a provider on the atlas yet. You can register a new site, or ask your
                ESDS contact to link your account.
              </p>
            )}

            {prefillNote && (
              <div className="flex items-center gap-2 rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-200">
                <BadgeCheck className="h-4 w-4 shrink-0" />
                <span>{prefillNote}</span>
              </div>
            )}

            {error && (
              <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
                {error}
              </div>
            )}

            {/* Identity & Coordinates */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {submissionType === 'claim_existing_pin' && (
                <Field label={isStaff ? 'Existing Facility ID *' : 'Your Site *'} required>
                  {!isStaff && mine ? (
                    <select
                      value={form.facility_id}
                      onChange={(e) =>
                        pickOwnSite(mine.sites.find((s) => s.facility_id === e.target.value), mine)
                      }
                      className={inputCls}
                    >
                      {mine.sites.map((s) => (
                        <option key={s.facility_id} value={s.facility_id}>
                          {s.site_name}
                        </option>
                      ))}
                    </select>
                  ) : (
                  <input
                    required
                    placeholder="e.g. IND_003"
                    value={form.facility_id}
                    onChange={(e) => setField('facility_id', e.target.value)}
                    className={inputCls}
                  />
                  )}
                </Field>
              )}
              {submissionType === 'map_unmapped_provider' && (
                <Field label="Atlas Provider ID *" required>
                  <input
                    required
                    readOnly={!isStaff}
                    placeholder="e.g. PRV_VERDA"
                    value={form.provider_id}
                    onChange={(e) => setField('provider_id', e.target.value)}
                    className={inputCls}
                  />
                </Field>
              )}
              <Field label="Provider Name *">
                <input
                  required={submissionType === 'new_facility'}
                  placeholder="e.g. Verda Cloud"
                  value={form.provider_name}
                  onChange={(e) => setField('provider_name', e.target.value)}
                  className={inputCls}
                />
              </Field>
              <Field label="Site / Campus Name *">
                <input
                  required={submissionType === 'new_facility'}
                  placeholder="e.g. Helsinki Hydro Pod 1"
                  value={form.site_name}
                  onChange={(e) => setField('site_name', e.target.value)}
                  className={inputCls}
                />
              </Field>
              {submissionType === 'new_facility' && (
                <Field label="Supply Bucket">
                  <select
                    value={form.supply_bucket}
                    onChange={(e) => setField('supply_bucket', e.target.value)}
                    className={inputCls}
                  >
                    <option value="neocloud">Neocloud</option>
                    <option value="sovereign_ai_factory">Sovereign AI Factory</option>
                    <option value="colocation_shell">Colocation Shell</option>
                    <option value="turnkey_oem">Turnkey OEM</option>
                    <option value="hyperscaler">Hyperscaler</option>
                  </select>
                </Field>
              )}
              <Field label="Country *">
                <input
                  required={submissionType !== 'claim_existing_pin'}
                  placeholder="e.g. Finland"
                  value={form.country}
                  onChange={(e) => setField('country', e.target.value)}
                  className={inputCls}
                />
              </Field>
              <Field label="City / Region *">
                <input
                  required={submissionType !== 'claim_existing_pin'}
                  placeholder="e.g. Helsinki"
                  value={form.city_or_region}
                  onChange={(e) => setField('city_or_region', e.target.value)}
                  className={inputCls}
                />
              </Field>
              <Field label={submissionType === 'claim_existing_pin' ? 'Latitude (auto from pin)' : 'Latitude (-90..90) *'}>
                <input
                  required={submissionType !== 'claim_existing_pin'}
                  type="number"
                  step="any"
                  min="-90"
                  max="90"
                  placeholder="e.g. 60.1699"
                  value={form.lat}
                  onChange={(e) => setField('lat', e.target.value)}
                  className={`${inputCls} font-mono`}
                />
              </Field>
              <Field label={submissionType === 'claim_existing_pin' ? 'Longitude (auto from pin)' : 'Longitude (-180..180) *'}>
                <input
                  required={submissionType !== 'claim_existing_pin'}
                  type="number"
                  step="any"
                  min="-180"
                  max="180"
                  placeholder="e.g. 24.9384"
                  value={form.lng}
                  onChange={(e) => setField('lng', e.target.value)}
                  className={`${inputCls} font-mono`}
                />
              </Field>
            </div>

            {/* Live Capacity & Pricing */}
            <div className="border-t border-hairline pt-4 space-y-3">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-champagne">
                <MapPin className="h-3.5 w-3.5" />
                Live Available Capacity &amp; Wholesale Pricing
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Field label="GPU Model *">
                  <select
                    required
                    value={form.available_gpu_model}
                    onChange={(e) => setField('available_gpu_model', e.target.value)}
                    className={`${inputCls} font-mono`}
                  >
                    <option value="" disabled>Select a GPU</option>
                    {GPU_OPTIONS.map((g) => (
                      <option key={g} value={g}>{g}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Available GPU Count *">
                  <input
                    required
                    type="number"
                    min="1"
                    max="131072"
                    value={form.available_gpu_count}
                    onChange={(e) => setField('available_gpu_count', e.target.value)}
                    className={`${inputCls} font-mono`}
                  />
                </Field>
                <Field label="Wholesale Rate (USD/GPU-hr) *">
                  <input
                    required
                    type="number"
                    step="0.01"
                    min="0.05"
                    placeholder="e.g. 4.80"
                    value={form.wholesale_usd_hr}
                    onChange={(e) => setField('wholesale_usd_hr', e.target.value)}
                    className={`${inputCls} font-mono`}
                  />
                </Field>
                <Field label="Commitment Tier *">
                  <select
                    required
                    value={form.commitment_offered}
                    onChange={(e) => setField('commitment_offered', e.target.value)}
                    className={inputCls}
                  >
                    <option value="" disabled>Select a commitment</option>
                    {COMMITMENT_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Handover Lead Time (Weeks) *">
                  <input
                    required
                    type="number"
                    min="0"
                    max="260"
                    value={form.handover_weeks}
                    onChange={(e) => setField('handover_weeks', e.target.value)}
                    className={`${inputCls} font-mono`}
                  />
                </Field>
                <Field label="Interconnect">
                  <select
                    value={form.interconnect_confirmed}
                    onChange={(e) => setField('interconnect_confirmed', e.target.value)}
                    className={inputCls}
                  >
                    {INTERCONNECT_OPTIONS.map((ic) => (
                      <option key={ic} value={ic}>
                        {ic === 'unverified_confirm_rfq' ? 'Confirm via RFQ' : ic}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Live Energized MW (Optional)">
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    placeholder="Leave blank if undisclosed"
                    value={form.energized_mw_live}
                    onChange={(e) => setField('energized_mw_live', e.target.value)}
                    className={`${inputCls} font-mono`}
                  />
                </Field>
                <Field label="Cooling Type">
                  <input
                    placeholder="e.g. Direct Liquid Cooling (DLC)"
                    value={form.cooling_type}
                    onChange={(e) => setField('cooling_type', e.target.value)}
                    className={inputCls}
                  />
                </Field>
                <Field label="Compliance / Certifications">
                  <input
                    placeholder="e.g. RBI; MeitY; ISO27001"
                    value={form.compliance_notes}
                    onChange={(e) => setField('compliance_notes', e.target.value)}
                    className={inputCls}
                  />
                </Field>
              </div>

              {/* Live Fair-Market ML Preview */}
              {(evalLoading || liveEval) && (
                <div className={`rounded-xl border p-3 text-xs ${liveEval ? verdictTone : 'border-hairline bg-obsidian text-muted'}`}>
                  {evalLoading && !liveEval ? (
                    <span>Checking the rate against the market…</span>
                  ) : liveEval ? (
                    <div className="flex items-center gap-2">
                      <Info className="h-4 w-4 shrink-0" />
                      <span>
                        Price check: <strong>{liveEval.verdict}</strong>
                      </span>
                    </div>
                  ) : null}
                </div>
              )}
            </div>

            {/* Contact & Evidence */}
            <div className="border-t border-hairline pt-4 space-y-3">
              <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
                <ShieldCheck className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                Verification Contact &amp; Evidence
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Field label="Contact Name *">
                  <input
                    required
                    placeholder="Full name"
                    value={form.contact_name}
                    onChange={(e) => setField('contact_name', e.target.value)}
                    className={inputCls}
                  />
                </Field>
                <Field label="Work Email *">
                  <input
                    required
                    type="email"
                    placeholder="ops@company.com"
                    value={form.contact_email}
                    onChange={(e) => setField('contact_email', e.target.value)}
                    className={inputCls}
                  />
                </Field>
                <Field label="Evidence / Spec URL (https://)">
                  <input
                    type="url"
                    placeholder="https://company.com/datacenter"
                    value={form.evidence_url}
                    onChange={(e) => setField('evidence_url', e.target.value)}
                    className={inputCls}
                  />
                </Field>
              </div>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-lg bg-ctaBg py-2.5 text-sm font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50 transition-colors"
            >
              {busy ? 'Submitting to ESDS Ops Queue…' : 'Submit Verified Capacity for Review'}
            </button>
          </form>
        )}
        <PublicFooter />
      </div>
    </div>
  );
}

const inputCls =
  'h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 text-xs text-ivory placeholder:text-muted focus:border-champagne/60 focus:outline-none';

function Field({ label, children }) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium text-muted">{label}</span>
      {children}
    </label>
  );
}
