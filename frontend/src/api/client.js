// A built app with no address set uses the site it is served from
const API_BASE = (import.meta.env.VITE_API_URL || (import.meta.env.DEV ? 'http://localhost:8000' : '')).replace(/\/$/, '');

// Sent when the server says the session has ended, so the app can ask the user to sign in again
export const SIGNED_OUT_EVENT = 'swaraj:signed-out';

// Validation errors arrive as a list; show the field and the reason, not raw JSON
function detailText(detail) {
  if (typeof detail === 'string') return detail;
  if (!Array.isArray(detail)) return JSON.stringify(detail);
  return detail
    .map((d) => `${(d.loc || []).filter((p) => p !== 'body').join(' › ').replaceAll('_', ' ')}: ${d.msg.replace('Value error, ', '')}`)
    .join('. ');
}

async function send(url, options) {
  try {
    return await fetch(url, { ...options, credentials: 'include' });
  } catch {
    throw new Error('Cannot reach the server. Check that it is running, then try again.');
  }
}

async function request(path, options = {}) {
  const url = `${API_BASE}${path}`;
  const isFormData = options.body instanceof FormData;
  const headers = isFormData
    ? options.headers || {}
    : { 'Content-Type': 'application/json', ...(options.headers || {}) };

  const resp = await send(url, { ...options, headers });
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const errJson = await resp.json();
      if (errJson.detail) detail = detailText(errJson.detail);
    } catch {
      // ignore json parse failure
    }
    if (resp.status === 401) window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
    const error = new Error(detail);
    error.status = resp.status;
    throw error;
  }
  return resp.json();
}

async function download(path, payload, filename) {
  const resp = await send(
    `${API_BASE}${path}`,
    payload
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }
      : {}
  );
  if (!resp.ok) {
    if (resp.status === 401) window.dispatchEvent(new Event(SIGNED_OUT_EVENT));
    const body = await resp.json().catch(() => null);
    const detail = body?.detail ? detailText(body.detail) : `error ${resp.status}`;
    throw new Error(`Download failed: ${detail}`);
  }
  const url = window.URL.createObjectURL(await resp.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

export const api = {
  baseUrl: API_BASE,
  health: () => request('/api/health'),
  whoAmI: () => request('/api/auth/me'),
  signInUrl: (returnTo) => `${API_BASE}/api/auth/login?return_to=${encodeURIComponent(returnTo)}`,
  signOut: () => request('/api/auth/logout', { method: 'POST' }),
  listPeople: () => request('/api/ops/people'),
  updatePerson: (userId, changes) =>
    request(`/api/ops/people/${encodeURIComponent(userId)}`, {
      method: 'POST',
      body: JSON.stringify(changes),
    }),
  getAuditLog: (beforeId) => request(`/api/ops/audit${beforeId ? `?before_id=${beforeId}` : ''}`),
  getMyProvider: () => request('/api/partners/me'),
  listMySubmissions: () => request('/api/partners/my-submissions'),
  listClientDocuments: () => request('/api/client-documents'),
  listClientRecipients: () => request('/api/client-documents/recipients'),
  shareClientDocument: (payload) =>
    request('/api/client-documents', { method: 'POST', body: JSON.stringify(payload) }),
  revokeClientDocument: (id) =>
    request(`/api/client-documents/${encodeURIComponent(id)}/revoke`, { method: 'POST' }),
  downloadClientDocument: (doc) =>
    download(`/api/client-documents/${encodeURIComponent(doc.document_id)}/download`, null, doc.filename),
  revokeSupplierLink: (dispatchId) =>
    request(`/api/rfq/dispatch/${encodeURIComponent(dispatchId)}/revoke`, { method: 'POST' }),
  renewSupplierLink: (dispatchId) =>
    request(`/api/rfq/dispatch/${encodeURIComponent(dispatchId)}/renew`, { method: 'POST' }),
  getMap: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) {
        qs.set(k, String(v));
      }
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request(`/api/map${suffix}`);
  },
  // Partner wholesale rates are returned only when the internal Brokerage Desk asks for them
  getFacility: (id, { includeWholesale = false } = {}) =>
    request(`/api/facilities/${encodeURIComponent(id)}${includeWholesale ? '?include_wholesale=true' : ''}`),
  getProviders: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) {
        qs.set(k, String(v));
      }
    });
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    return request(`/api/providers${suffix}`);
  },
  getChips: () => request('/api/chips'),
  parseBriefJson: (raw_text, is_confidential) =>
    request('/api/briefs/parse', {
      method: 'POST',
      body: JSON.stringify({ raw_text, is_confidential }),
    }),
  parseBriefForm: (formData) =>
    request('/api/briefs/parse', {
      method: 'POST',
      body: formData,
    }),
  matchBrief: (spec) =>
    request('/api/briefs/match', {
      method: 'POST',
      body: JSON.stringify(spec),
    }),
  compareEvaluate: (payload) =>
    request('/api/compare/evaluate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getSovereigntyScorecard: (payload) =>
    request('/api/sovereignty/scorecard', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listBriefs: () => request('/api/briefs'),
  getBrief: (briefId) => request(`/api/briefs/${encodeURIComponent(briefId)}`),
  createRFQ: (payload) =>
    request('/api/rfq/create', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listRFQs: () => request('/api/rfq/list'),
  getRFQ: (rfqId) => request(`/api/rfq/${encodeURIComponent(rfqId)}`),
  closeRFQ: (rfqId) =>
    request(`/api/rfq/${encodeURIComponent(rfqId)}/close`, { method: 'POST' }),
  getVendorRFQ: (token) => request(`/api/rfq/token/${encodeURIComponent(token)}`),
  submitVendorQuote: (token, payload) =>
    request(`/api/rfq/token/${encodeURIComponent(token)}/quote`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  createBenchmark: (payload) =>
    request('/api/benchmarks', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getDemandRadar: () => request('/api/analytics/demand-radar'),
  getAttribution: () => request('/api/attribution'),
  checkPartnerPrice: (payload) =>
    request('/api/partners/price-check', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getPricingModelStats: () => request('/api/pricing/model-stats'),
  getBrokerageDefaults: () => request('/api/brokerage/defaults'),
  simulateBrokerage: (payload) =>
    request('/api/brokerage/simulate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  createPartnerSubmission: (payload) =>
    request('/api/partners/submissions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  listPartnerSubmissions: (status) =>
    request(`/api/partners/submissions${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  approvePartnerSubmission: (submissionId, reviewer_notes = null) =>
    request(`/api/partners/submissions/${encodeURIComponent(submissionId)}/approve`, {
      method: 'POST',
      body: JSON.stringify({ reviewer_notes }),
    }),
  rejectPartnerSubmission: (submissionId, reviewer_notes = null) =>
    request(`/api/partners/submissions/${encodeURIComponent(submissionId)}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reviewer_notes }),
    }),
  getSystemStatus: () => request('/api/ops/status'),
  getFreshness: (staleDays) => request(`/api/ops/freshness?stale_days=${staleDays}`),
  probeFreshness: () => request('/api/ops/freshness/probe', { method: 'POST', body: '{}' }),
  listLiveOverlays: () => request('/api/partners/overlays'),
  deleteLiveOverlay: (overlayId) =>
    request(`/api/partners/overlays/${encodeURIComponent(overlayId)}`, {
      method: 'DELETE',
    }),
  getSales: () => request('/api/sales/overview'),
  previewQuote: (quote) => request('/api/sales/quotes/preview', { method: 'POST', body: JSON.stringify(quote) }),
  saveQuote: (quote, quoteId) =>
    request(`/api/sales/quotes${quoteId ? `/${encodeURIComponent(quoteId)}` : ''}`, {
      method: quoteId ? 'PUT' : 'POST',
      body: JSON.stringify(quote),
    }),
  // kind: quotes, contracts or invoices
  salesStep: (kind, id, step, payload) =>
    request(`/api/sales/${kind}/${encodeURIComponent(id)}/${step}`, {
      method: 'POST',
      ...(payload ? { body: JSON.stringify(payload) } : {}),
    }),
  downloadSalesPdf: (kind, id, number) =>
    download(`/api/sales/${kind}/${encodeURIComponent(id)}/pdf`, null, `${number}.pdf`),
  getGpuHealth: () => request('/api/telemetry/overview'),
  connectCluster: (cluster) => request('/api/telemetry/clusters', { method: 'POST', body: JSON.stringify(cluster) }),
  disconnectCluster: (id) => request(`/api/telemetry/clusters/${encodeURIComponent(id)}/disconnect`, { method: 'POST' }),
  getPilots: (rfqId) => request(`/api/telemetry/pilots?rfq_id=${encodeURIComponent(rfqId)}`),
  startPilot: (pilot) => request('/api/telemetry/pilots', { method: 'POST', body: JSON.stringify(pilot) }),
  // step: finish or cancel
  pilotStep: (id, step) => request(`/api/telemetry/pilots/${encodeURIComponent(id)}/${step}`, { method: 'POST' }),
  getMarketSummary: () => request('/api/market/summary'),
  getMarketData: () => request('/api/market/overview'),
  setMarketSource: (id, settings) =>
    request(`/api/market/sources/${encodeURIComponent(id)}`, { method: 'POST', body: JSON.stringify(settings) }),
  collectMarketSource: (id) => request(`/api/market/sources/${encodeURIComponent(id)}/collect`, { method: 'POST' }),
  getMarketChange: (id) => request(`/api/market/changes/${encodeURIComponent(id)}`),
  decideMarketChanges: (change_ids, decision) =>
    request('/api/market/changes/decide', { method: 'POST', body: JSON.stringify({ change_ids, decision }) }),
  publishMarketData: () => request('/api/market/publish', { method: 'POST' }),
  useMarketVersion: (id) => request(`/api/market/versions/${encodeURIComponent(id)}/use`, { method: 'POST' }),
  getRateCard: () => request('/api/rate-card'),
  estimateFromRateCard: (payload) =>
    request('/api/rate-card/estimate', { method: 'POST', body: JSON.stringify(payload) }),
  downloadRateCard: (isSample) =>
    download('/api/rate-card/template', null, isSample ? 'ESDS_Rate_Card_SAMPLE.xlsx' : 'ESDS_Rate_Card.xlsx'),
  uploadRateCard: (file, confirm) => {
    const body = new FormData();
    body.append('file', file);
    body.append('confirm', String(confirm));
    return request('/api/rate-card/upload', { method: 'POST', body });
  },
  exportBOQ: (payload) =>
    download(
      '/api/export/boq',
      payload,
      `${(payload.anonymized_code || 'ESDS_AI_Factory_BoQ').replace(/\s+/g, '_')}.xlsx`
    ),
  exportProposal: (payload) =>
    download(
      '/api/export/proposal-pdf',
      payload,
      payload.include_internal_margin ? 'ESDS-INTERNAL-PROPOSAL-MARGIN.pdf' : 'ESDS-AI-PROPOSAL.pdf'
    ),
};
