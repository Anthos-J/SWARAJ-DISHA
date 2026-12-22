// Brokerage Desk inputs, shared by the comparison page, match rail and exports.
export const DEFAULT_BROKERAGE_DESK = {
  wholesaleRate: '4.10',
  fxRate: '85', // replaced by the configured rate from /api/brokerage/defaults
  fxEdited: false,
  spreadPct: 6,
  swarajCloud: true,
  swarajBodhi: true,
  managedSec: true,
  fxHedge: true,
  revealPartners: false, // when true, client files name partners instead of "Partner A"
  sourceLabel: 'Manual / Reference Rate',
};

const ATTACH_PCT = { swarajCloud: 8.0, swarajBodhi: 5.0, managedSec: 4.0, fxHedge: 3.0 };

export function buildBrokerageScenario(desk, { gpuLabel, gpuCount, contractMonths }) {
  const wholesale = Number(desk.wholesaleRate);
  const fx = Number(desk.fxRate);
  if (!Number.isFinite(wholesale) || wholesale <= 0 || !Number.isFinite(fx) || fx <= 0) return null;
  return {
    gpu_label: gpuLabel,
    gpu_count: gpuCount,
    contract_months: contractMonths,
    wholesale_usd_hr: wholesale,
    fx_usd_to_inr: fx,
    wholesale_spread_pct: desk.spreadPct,
    include_swaraj_portable_cloud: desk.swarajCloud,
    swaraj_portable_cloud_pct: ATTACH_PCT.swarajCloud,
    include_swaraj_bodhi_aiops: desk.swarajBodhi,
    swaraj_bodhi_aiops_pct: ATTACH_PCT.swarajBodhi,
    include_managed_security: desk.managedSec,
    managed_security_pct: ATTACH_PCT.managedSec,
    include_fx_hedge_buffer: desk.fxHedge,
    fx_hedge_buffer_pct: ATTACH_PCT.fxHedge,
  };
}

/** ESDS client rate for one partner wholesale rate, using the desk's markup. */
export function clientRateFromWholesale(wholesaleUsdHr, desk) {
  const markup = Object.entries(ATTACH_PCT).reduce(
    (sum, [key, pct]) => sum + (desk[key] ? pct : 0),
    desk.spreadPct
  );
  return wholesaleUsdHr * (1 + markup / 100);
}
