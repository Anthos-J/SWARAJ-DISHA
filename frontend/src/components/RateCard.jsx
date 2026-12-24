import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Download } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import { COMMITMENT_LABELS, formatDate, formatInr, formatRate, formatUsd } from '../utils/formatters';
import LoadError from './LoadError';
import RateCardUpload from './RateCardUpload';
import SampleTag from './SampleTag';

const TERMS = [1, 3, 5];
const DEFAULT_GPU = 'B300';
const MAX_GPUS = 131072;
const termLabel = (years) => `${years} year${years > 1 ? 's' : ''}`;
const INPUT = 'h-9 w-full rounded-lg border border-hairline bg-obsidian px-2.5 font-mono text-xs text-ivory focus:border-champagne/60 focus:outline-none';
const PANEL = 'rounded-xl border border-hairline bg-panel';

export default function RateCard() {
  const { activeMatch, showToast, setActiveView, setQuoteSeed } = useAtlas();
  const { isOps } = useAuth();
  const [card, setCard] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [gpu, setGpu] = useState(activeMatch?.sizing.selected_gpu || DEFAULT_GPU);
  const [count, setCount] = useState(String(activeMatch?.sizing.gpu_count || 64));
  const [term, setTerm] = useState(3);
  const [indiaOnly, setIndiaOnly] = useState(false);
  const [quantities, setQuantities] = useState({});

  useEffect(() => {
    let current = true;
    setError(null);
    api
      .getRateCard()
      .then((res) => {
        if (!current) return;
        setCard(res);
        setQuantities({});
        const labels = res.gpus.map((g) => g.gpu_label);
        setGpu((g) => (labels.includes(g) ? g : labels.includes(DEFAULT_GPU) ? DEFAULT_GPU : labels[0]));
      })
      .catch((err) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [attempt]);

  const need = useMemo(() => {
    const gpuCount = Number(count);
    if (!card || card.is_expired || !Number.isInteger(gpuCount) || gpuCount < 1 || gpuCount > MAX_GPUS) return null;
    const services = card.services
      .filter((s) => s[`inr_${term}yr`] != null && Number(quantities[s.name]) > 0)
      .map((s) => ({ name: s.name, quantity: Number(quantities[s.name]) }));
    return { gpu_label: gpu, gpu_count: gpuCount, term_years: term, india_only: indiaOnly, services };
  }, [card, gpu, count, term, indiaOnly, quantities]);

  if (error) {
    return (
      <div className="flex h-full items-center justify-center bg-obsidian text-center">
        <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />
      </div>
    );
  }
  if (!card) {
    return (
      <div role="status" className="flex h-full items-center justify-center bg-obsidian text-sm text-muted">
        Loading the rate card...
      </div>
    );
  }

  const makeQuote = () => {
    setQuoteSeed({
      title: `${need.gpu_count} × ${need.gpu_label} for ${termLabel(need.term_years)}`,
      client_name: activeMatch?.client_name,
      brief_id: activeMatch?.brief_id,
      term_months: need.term_years * 12,
      lines: [
        { item: need.gpu_label, quantity: need.gpu_count },
        ...need.services.map((s) => ({ item: s.name, quantity: s.quantity })),
      ],
    });
    setActiveView('sales');
  };
  const download = () => api.downloadRateCard(card.is_sample).catch((err) => showToast(err.message, 'warn'));
  const replaced = (res) => {
    showToast(`The rate card is now "${res.name}".`, 'success');
    setAttempt((n) => n + 1);
  };

  return (
    <div className="h-full space-y-4 overflow-y-auto bg-obsidian p-4 pb-12 lg:p-6 lg:pb-12">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 font-display text-2xl font-semibold text-ivory">
            ESDS Rate Card {card.is_sample && <SampleTag />}
          </h1>
          <p className="mt-1 text-xs text-muted">
            {card.name}
            {card.uploaded_at && ` · uploaded ${formatDate(card.uploaded_at)} by ${card.uploaded_by}`}
            {card.valid_until && ` · valid until ${formatDate(card.valid_until)}`} · before GST · for ESDS sites in India
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={download}
            className="flex items-center gap-1.5 rounded-lg border border-hairline bg-panel px-3 py-2 text-xs font-medium text-ivory hover:border-champagne"
          >
            <Download className="h-3.5 w-3.5" /> Download as Excel
          </button>
          {isOps && <RateCardUpload onReplaced={replaced} />}
        </div>
      </div>

      {(card.is_sample || card.is_expired) && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>
            {card.is_expired ? (
              <><strong>This rate card has expired.</strong> Its prices are no longer used. Upload a new one.</>
            ) : (
              <>
                <strong>Sample prices.</strong> These are made up for the demo, not ESDS prices. To use real ones, download
                the Excel, fill it in, and upload it.
              </>
            )}
          </p>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="min-w-0 space-y-4 xl:col-span-7">
          <PriceTable
            title="GPUs"
            note="Rupees per GPU per hour"
            term={term}
            rows={card.gpus.map((g) => ({ ...g, key: g.gpu_label, name: g.gpu_label }))}
            fx={card.fx_usd_to_inr}
          />
          <PriceTable
            title="Services"
            note="Rupees per unit. Enter a quantity to add a service to the price."
            term={term}
            rows={card.services.map((s) => ({
              ...s,
              key: s.name,
              detail: `${s.category} · per ${s.unit}${s.billing === 'monthly' ? ' per month' : ', one-time'}`,
            }))}
            quantities={quantities}
            onQuantity={(name, value) => setQuantities((q) => ({ ...q, [name]: value }))}
          />
        </div>
        <section aria-labelledby="need-title" className={`${PANEL} min-w-0 space-y-4 self-start p-4 xl:col-span-5`}>
          <h2 id="need-title" className="font-display text-sm font-semibold text-ivory">Price a client's need</h2>
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1 text-[11px] text-muted">
              GPU model
              <select value={gpu} onChange={(e) => setGpu(e.target.value)} className={INPUT}>
                {card.gpus.map((g) => <option key={g.gpu_label}>{g.gpu_label}</option>)}
              </select>
            </label>
            <label className="space-y-1 text-[11px] text-muted">
              Number of GPUs
              <input type="number" min="1" max={MAX_GPUS} value={count} onChange={(e) => setCount(e.target.value)} className={INPUT} />
            </label>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div role="group" aria-label="Contract length" className="flex rounded-lg border border-hairline bg-obsidian p-0.5">
              {TERMS.map((t) => (
                <button
                  key={t}
                  type="button"
                  aria-pressed={term === t}
                  onClick={() => setTerm(t)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium ${term === t ? 'bg-ctaBg text-ctaFg' : 'text-muted hover:text-ivory'}`}
                >
                  {termLabel(t)}
                </button>
              ))}
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-ivory">
              <input type="checkbox" checked={indiaOnly} onChange={(e) => setIndiaOnly(e.target.checked)} />
              Compare sites in India only
            </label>
          </div>
          {need ? (
            <>
              <button type="button" onClick={makeQuote} className="w-full rounded-lg bg-ctaBg px-3 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover">
                Make a quote from this
              </button>
              <Estimate need={need} />
            </>
          ) : (
            <p className="text-xs text-muted">
              {card.is_expired ? 'Prices return when a new rate card is uploaded.' : 'Enter a whole number of GPUs, 1 or more.'}
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

function PriceTable({ title, note, term, rows, fx, quantities, onQuantity }) {
  // With a quantity column there is room for one term on a phone, so show the chosen one
  const phone = (t) => (onQuantity && t !== term ? 'hidden sm:table-cell' : '');
  return (
    <section className={PANEL}>
      <div className="px-4 pb-2 pt-3">
        <h2 className="font-display text-sm font-semibold text-ivory">{title}</h2>
        <p className="text-[11px] text-muted">{note}</p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="border-y border-hairline bg-elevated text-[10px] text-muted">
            <tr>
              <th className="px-3 py-2 sm:px-4">{title === 'GPUs' ? 'Model' : 'Service'}</th>
              {TERMS.map((t) => (
                <th key={t} className={`px-2 py-2 text-right ${phone(t)} ${t === term ? 'text-ivory' : ''}`}>{termLabel(t)}</th>
              ))}
              {onQuantity && <th className="px-3 py-2 text-right sm:px-4">Quantity</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/70">
            {rows.map((r) => (
              <tr key={r.key}>
                <td className="px-3 py-2 sm:px-4">
                  <div className="font-medium text-ivory">{r.name}</div>
                  {r.detail && <div className="text-[10px] text-muted">{r.detail}</div>}
                </td>
                {TERMS.map((t) => {
                  const price = r[`inr_${t}yr`];
                  return (
                    <td
                      key={t}
                      className={`px-2 py-2 text-right font-mono tabular-nums ${phone(t)} ${t === term ? 'bg-champagne/10 font-semibold text-ivory' : 'text-muted'}`}
                    >
                      {price == null ? <span className="font-sans text-[10px]">Enterprise Quote</span> : formatInr(price)}
                      {fx && price != null && <div className="text-[10px] font-normal text-muted">{formatRate(price / fx)}</div>}
                    </td>
                  );
                })}
                {onQuantity && (
                  <td className="px-3 py-2 text-right sm:px-4">
                    <input
                      type="number"
                      min="0"
                      max="1000000"
                      placeholder="0"
                      aria-label={`Quantity of ${r.name}`}
                      disabled={r[`inr_${term}yr`] == null}
                      value={quantities[r.name] ?? ''}
                      onChange={(e) => onQuantity(r.name, e.target.value)}
                      className="h-8 w-16 rounded-lg border border-hairline bg-obsidian px-2 text-right font-mono text-xs text-ivory focus:border-champagne/60 focus:outline-none disabled:opacity-40"
                    />
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Estimate({ need }) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true; // an older answer never replaces a newer one
    setLoading(true);
    const timer = window.setTimeout(() => {
      api
        .estimateFromRateCard(need)
        .then((res) => {
          if (!current) return;
          setResult(res);
          setError(null);
        })
        .catch((err) => current && setError(err.message))
        .finally(() => current && setLoading(false));
    }, 200);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [need, attempt]);

  if (error) return <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />;
  if (!result) return <p role="status" className="text-xs text-muted">Working out the price...</p>;

  const esds = result.esds_usd_per_gpu_hour;
  return (
    <div aria-busy={loading} className={`space-y-4 ${loading ? 'opacity-60' : ''}`}>
      <div className="rounded-lg border border-hairline bg-obsidian p-3">
        <div className="flex items-center gap-2 text-[11px] text-muted">
          ESDS total for {termLabel(result.term_years)} {result.is_sample && <SampleTag />}
        </div>
        <div className="mt-0.5 font-mono text-2xl font-semibold tabular-nums text-ivory">{formatInr(result.total_inr, true)}</div>
        {result.total_usd != null && (
          <div className="text-[11px] text-muted">
            {formatUsd(result.total_usd, true)} at ₹{result.fx_usd_to_inr} per USD, before GST
          </div>
        )}
        <dl className="mt-3 space-y-2 border-t border-hairline pt-2 text-xs">
          {result.lines.map((line) => (
            <div key={line.label} className="flex items-start justify-between gap-3">
              <dt className="min-w-0 text-ivory">
                {line.label}
                <div className="text-[10px] text-muted">{line.detail}</div>
              </dt>
              <dd className="shrink-0 font-mono tabular-nums text-ivory">{formatInr(line.total_inr, true)}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div>
        <h3 className="text-xs font-semibold text-ivory">Next to other companies, {result.gpu_label} per GPU-hour</h3>
        <p className="text-[11px] text-muted">
          GPU price only. Public list prices, which may be for a different contract length.
        </p>
        <table className="mt-2 w-full text-left text-xs">
          <thead className="border-b border-hairline text-[10px] text-muted">
            <tr>
              <th className="py-1.5 pr-2">Company</th>
              <th className="px-2 py-1.5 text-right">Price</th>
              <th className="py-1.5 pl-2 text-right">Against ESDS</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/70">
            <tr className="bg-emerald-50 dark:bg-emerald-500/10">
              <td className="py-2 pl-2 pr-2">
                <div className="flex items-center gap-1.5 font-semibold text-emerald-800 dark:text-emerald-300">
                  ESDS {result.is_sample && <SampleTag />}
                </div>
                <div className="text-[10px] text-muted">India · {termLabel(result.term_years)}</div>
              </td>
              <td className="px-2 py-2 text-right font-mono tabular-nums text-ivory">
                {formatRate(esds)}
                {esds != null && <div className="text-[10px] text-muted">{formatInr(result.esds_inr_per_gpu_hour)}</div>}
              </td>
              <td />
            </tr>
            {result.market.map((m) => (
              <tr key={m.provider_name}>
                <td className="py-2 pl-2 pr-2">
                  <div className="font-medium text-ivory">{m.provider_name}</div>
                  <div className="text-[10px] text-muted">
                    {m.country} · {COMMITMENT_LABELS[m.commitment_tier] || m.commitment_tier}
                  </div>
                </td>
                <td className="px-2 py-2 text-right font-mono tabular-nums text-ivory">
                  {formatRate(m.usd_per_gpu_hour)}
                  <div className="text-[10px] text-muted">{formatInr(Math.round(m.inr_per_gpu_hour))}</div>
                </td>
                <td className="py-2 pl-2 pr-2 text-right text-muted">{against(m.vs_esds_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-[11px] text-muted">
          {result.market.length === 0
            ? 'No other company lists a public price for this GPU here.'
            : `${result.market.length < result.market_companies ? `Lowest ${result.market.length} of ${result.market_companies}` : result.market_companies} compan${result.market_companies === 1 ? 'y' : 'ies'}. Middle price: ${formatRate(result.market_median_usd)}.`}
        </p>
      </div>
    </div>
  );
}

function against(pct) {
  if (pct == null) return '—';
  if (Math.abs(pct) < 0.5) return 'Same';
  return `${Math.abs(pct).toFixed(0)}% ${pct > 0 ? 'higher' : 'lower'}`;
}
