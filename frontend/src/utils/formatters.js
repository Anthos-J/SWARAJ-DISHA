// Fallback only: the live text comes from /api/attribution
export const ATTRIBUTION = 'Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS';

// Distinct minimalist pin palette — ESDS is the ONLY green on the map
export const BUCKET_META = {
  esds_native: {
    label: 'ESDS Native',
    short: 'ESDS',
    color: '#16A34A',
    darkColor: '#10B981',
    bgClass: 'bg-emerald-50 text-emerald-800 border-emerald-300 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/40',
    dotClass: 'bg-green-600',
    matchable: true,
  },
  sovereign_ai_factory: {
    label: 'Sovereign AI Factory',
    short: 'Sovereign',
    color: '#D97706',
    darkColor: '#F59E0B',
    bgClass: 'bg-amber-50 text-amber-800 border-amber-300 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/40',
    dotClass: 'bg-amber-600',
    matchable: true,
  },
  neocloud: {
    label: 'Neocloud',
    short: 'Neocloud',
    color: '#2563EB',
    darkColor: '#38BDF8',
    bgClass: 'bg-blue-50 text-blue-800 border-blue-300 dark:bg-sky-500/15 dark:text-sky-300 dark:border-sky-500/40',
    dotClass: 'bg-blue-600',
    matchable: true,
  },
  hyperscaler: {
    label: 'Hyperscaler',
    short: 'Hyperscaler',
    color: '#DC2626',
    darkColor: '#EF4444',
    bgClass: 'bg-red-50 text-red-800 border-red-300 dark:bg-red-500/15 dark:text-red-300 dark:border-red-500/40',
    dotClass: 'bg-red-600',
    matchable: true,
  },
  turnkey_oem: {
    label: 'Turnkey OEM',
    short: 'OEM',
    color: '#7C3AED',
    darkColor: '#A78BFA',
    bgClass: 'bg-violet-50 text-violet-800 border-violet-300 dark:bg-violet-500/15 dark:text-violet-300 dark:border-violet-500/40',
    dotClass: 'bg-violet-600',
    matchable: true,
  },
  colocation_shell: {
    label: 'Colocation Shell',
    short: 'Colocation',
    color: '#78716C',
    darkColor: '#A8A29E',
    bgClass: 'bg-stone-100 text-stone-800 border-stone-300 dark:bg-stone-500/20 dark:text-stone-300 dark:border-stone-500/40',
    dotClass: 'bg-stone-500',
    matchable: true,
  },
  captive_intel: {
    label: 'Captive Intel',
    short: 'Captive',
    color: '#94A3B8',
    darkColor: '#64748B',
    bgClass: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-zinc-600/20 dark:text-zinc-300 dark:border-zinc-600/40',
    dotClass: 'bg-slate-400',
    matchable: false,
  },
  depin_marketplace: {
    label: 'DePIN Marketplace',
    short: 'DePIN',
    color: '#94A3B8',
    darkColor: '#64748B',
    bgClass: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-zinc-600/20 dark:text-zinc-300 dark:border-zinc-600/40',
    dotClass: 'bg-slate-400',
    matchable: false,
  },
  consumer_only_cloud: {
    label: 'Consumer Cloud',
    short: 'Consumer',
    color: '#94A3B8',
    darkColor: '#64748B',
    bgClass: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-zinc-600/20 dark:text-zinc-300 dark:border-zinc-600/40',
    dotClass: 'bg-slate-400',
    matchable: false,
  },
};

export const PRECISION_LABELS = {
  partner_verified: {
    label: 'Partner-Verified Live',
    tone: 'text-emerald-800 border-emerald-300 bg-emerald-50 dark:text-emerald-300 dark:border-emerald-500/40 dark:bg-emerald-500/15',
  },
  city_county_verified: {
    label: 'City/County Verified',
    tone: 'text-emerald-700 border-emerald-300 bg-emerald-50 dark:text-emerald-300 dark:border-emerald-500/30 dark:bg-emerald-500/10',
  },
  exact_city: {
    label: 'Exact City',
    tone: 'text-emerald-700 border-emerald-300 bg-emerald-50 dark:text-emerald-300 dark:border-emerald-500/30 dark:bg-emerald-500/10',
  },
  hq_verified: {
    label: 'HQ Verified',
    tone: 'text-amber-800 border-amber-300 bg-amber-50 dark:text-champagne dark:border-champagne/30 dark:bg-champagne/10',
  },
  metro_hub: {
    label: 'Metro Hub',
    tone: 'text-amber-800 border-amber-300 bg-amber-50 dark:text-amber-300 dark:border-amber-500/30 dark:bg-amber-500/10',
  },
  amcompute_region_centroid: {
    label: 'Region Centroid',
    tone: 'text-orange-800 border-orange-300 bg-orange-50 dark:text-orange-300 dark:border-orange-500/30 dark:bg-orange-500/10',
  },
  capital_country_level: {
    label: 'Capital / Country Level',
    tone: 'text-orange-800 border-orange-300 bg-orange-50 dark:text-orange-300 dark:border-orange-500/30 dark:bg-orange-500/10',
  },
};

export const COMMITMENT_LABELS = {
  on_demand: 'On-Demand',
  spot: 'Spot',
  reserved_short: 'Reserved (Short)',
  reserved_1yr: '1-Yr Reserved',
  reserved_2yr: '2-Yr Reserved',
  reserved_3yr_plus: '3-Yr+ Reserved',
  reserved_unspecified: 'Reserved (Unspec.)',
  indicative_quote: 'Indicative Quote',
  rate_card_1yr: 'ESDS 1-Yr Rate',
  rate_card_3yr: 'ESDS 3-Yr Rate',
  rate_card_5yr: 'ESDS 5-Yr Rate',
};

export const EXECUTIVE_PRESETS = [
  {
    id: 'bfsi',
    label: 'Indian BFSI Sovereign Bank',
    badge: 'ESDS Native + RBI/MeitY',
    is_confidential: true,
    raw_text:
      'Need 64 NVIDIA B300 GPUs for regulated financial LLM training and low-latency inference under RBI & MeitY data residency in India within 90 days.',
    spec: {
      client_name: 'Confidential Indian Tier-1 BFSI Bank',
      is_confidential: true,
      workload_type: 'pre_training',
      model_params_b: 70,
      concurrent_users: 25000,
      precision: 'bf16',
      requested_gpu: 'B300',
      requested_gpu_count: 64,
      ownership_mode: 'rent_cloud',
      target_region: 'India',
      residency_country: 'India',
      compliance_required: ['RBI', 'MeitY', 'India_Data_Residency'],
      timeline_weeks: 13,
      contract_months: 36,
    },
  },
  {
    id: 'hybrid',
    label: 'Global Hybrid Train + India Infer',
    badge: '2-Region Split Arc',
    is_confidential: false,
    raw_text:
      'Pre-train a 70B multilingual model cost-effectively and deploy strict India-resident real-time inference for 1.5M users over a 36-month contract.',
    spec: {
      client_name: 'IndicGenAI Multilingual Research Lab',
      is_confidential: false,
      workload_type: 'hybrid_train_infer',
      model_params_b: 70,
      concurrent_users: 1500000,
      precision: 'fp8',
      requested_gpu: 'B300',
      requested_gpu_count: null,
      ownership_mode: 'rent_cloud',
      target_region: 'India',
      residency_country: 'India',
      compliance_required: ['India_Data_Residency', 'MeitY'],
      timeline_weeks: 16,
      contract_months: 36,
    },
  },
  {
    id: 'build',
    label: 'Private Build-to-Own AI Factory',
    badge: '128× GB200 OEM + Colo',
    is_confidential: true,
    raw_text:
      'We want to purchase and own a turnkey 128-GPU GB200 NVL72 liquid-cooled private AI factory deployed in an energized colocation facility.',
    spec: {
      client_name: 'Confidential Industrial Conglomerate',
      is_confidential: true,
      workload_type: 'pre_training',
      model_params_b: 120,
      concurrent_users: 10000,
      precision: 'bf16',
      requested_gpu: 'GB200',
      requested_gpu_count: 128,
      ownership_mode: 'build_own',
      target_region: 'Global',
      residency_country: null,
      compliance_required: ['ISO27001'],
      timeline_weeks: 24,
      contract_months: 36,
    },
  },
];

export function formatUsd(val, compact = false) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Enterprise Quote';
  const num = Number(val);
  if (compact) {
    if (Math.abs(num) >= 1_000_000_000) return `$${(num / 1_000_000_000).toFixed(2)}B`;
    if (Math.abs(num) >= 1_000_000) return `$${(num / 1_000_000).toFixed(2)}M`;
    if (Math.abs(num) >= 1_000) return `$${(num / 1_000).toFixed(1)}K`;
  }
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 0,
  }).format(num);
}

export function formatDate(iso, withTime = false) {
  const date = new Date(iso);
  if (!iso || Number.isNaN(date.getTime())) return '—';
  const options = { day: 'numeric', month: 'short', year: 'numeric' };
  return withTime
    ? date.toLocaleString('en-IN', { ...options, hour: '2-digit', minute: '2-digit' })
    : date.toLocaleDateString('en-IN', options);
}

export function formatRate(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Enterprise Quote';
  return `$${Number(val).toFixed(2)}/hr`;
}

export function formatMw(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Undisclosed';
  return `${Number(val).toLocaleString('en-US', { maximumFractionDigits: 1 })} MW`;
}

const INR = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2, minimumFractionDigits: 0 });

// Rupees in full, or in lakh and crore when compact. An empty price is never shown as zero.
export function formatInr(val, compact = false) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'Enterprise Quote';
  const num = Number(val);
  if (compact && num >= 9_995_000) return `₹${(num / 10_000_000).toFixed(2)} Cr`;
  if (compact && num >= 100_000) return `₹${(num / 100_000).toFixed(2)} lakh`;
  // Paise show as two digits, or not at all
  const text = INR.format(num);
  return /\.\d$/.test(text) ? `${text}0` : text;
}

// Sales amounts arrive as whole paise or cents
export function formatMoney(minor, currency) {
  if (minor === null || minor === undefined) return '—';
  if (currency === 'INR') return formatInr(minor / 100);
  return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(minor / 100);
}

export function formatInrCr(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '—';
  return `₹${Number(val).toLocaleString('en-US', { maximumFractionDigits: 1 })} Cr`;
}

export function getBucketMeta(bucket) {
  return (
    BUCKET_META[bucket] || {
      label: bucket || 'Unknown',
      short: bucket || '?',
      color: '#64748B',
      bgClass: 'bg-slate-100 text-slate-700 border-slate-300 dark:bg-zinc-600/20 dark:text-zinc-300 dark:border-zinc-600/40',
      dotClass: 'bg-slate-500',
      matchable: false,
    }
  );
}

export function formatInterconnect(val) {
  if (!val || val === 'unverified_confirm_rfq') return 'Confirm via RFQ';
  return val;
}
