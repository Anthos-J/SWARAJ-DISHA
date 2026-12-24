import React, { useEffect, useMemo, useState } from 'react';
import { ArrowLeft, Plus, Trash2 } from 'lucide-react';
import { api } from '../api/client';
import { formatInr, formatMoney } from '../utils/formatters';
import LoadError from './LoadError';
import SampleTag from './SampleTag';

const PANEL = 'rounded-xl border border-hairline bg-panel p-4 space-y-3';
const SMALL_BUTTON =
  'flex items-center gap-1 rounded-lg border border-hairline px-2.5 py-1.5 text-xs font-medium text-ivory hover:border-champagne';
const BILLING = { hourly: 'Per hour (730 a month)', monthly: 'Per month', one_time: 'One time' };
// GSTIN left empty on purpose: a made-up number could belong to a real company
const SAMPLE_CLIENT = {
  name: 'Sample Client Pvt Ltd',
  contact_name: 'Sample Contact',
  contact_email: 'contact@example.com',
  address: '1 Sample Road, Bengaluru',
  country: 'India',
  state_code: '29',
  gstin: '',
};
const EMPTY_CLIENT = { name: '', contact_name: '', contact_email: '', address: '', country: 'India', state_code: '', gstin: '' };
const TYPED_LINE = { source: 'typed', description: '', unit: '', billing: 'monthly', quantity: '1', unit_price_inr: '' };

let nextKey = 1;
const withKey = (line) => ({ ...line, key: nextKey++ });

function addDays(iso, days) {
  const day = new Date(`${iso}T00:00:00Z`);
  day.setUTCDate(day.getUTCDate() + days);
  return day.toISOString().slice(0, 10);
}

// A saved quote goes back into the same shape the form sends
export function formFromQuote({ content }) {
  return {
    title: content.title,
    client: { ...EMPTY_CLIENT, ...content.client, state_code: content.client.state_code || '', gstin: content.client.gstin || '' },
    term_months: String(content.term_months),
    discount_pct: String(content.discount_pct),
    valid_until: content.valid_until,
    notes: content.notes,
    brief_id: content.brief_id,
    lines: content.lines.map((l) =>
      withKey(
        l.source === 'rate_card'
          ? { source: 'rate_card', item: l.item, quantity: String(l.quantity) }
          : { ...TYPED_LINE, description: l.description, unit: l.unit, billing: l.billing, quantity: String(l.quantity), unit_price_inr: String(l.unit_price_inr) }
      )
    ),
  };
}

export function formFromSeed(seed, today) {
  return {
    title: seed?.title || '',
    client: { ...EMPTY_CLIENT, name: seed?.client_name || '' },
    term_months: String(seed?.term_months || 36),
    discount_pct: '0',
    valid_until: addDays(today, 30),
    notes: '',
    brief_id: seed?.brief_id || null,
    lines: (seed?.lines || []).map((l) => withKey({ source: 'rate_card', item: l.item, quantity: String(l.quantity) })),
  };
}

function payloadFrom(form) {
  const india = form.client.country.trim().toLowerCase() === 'india';
  return {
    ...form,
    term_months: Number(form.term_months),
    discount_pct: Number(form.discount_pct || 0),
    client: {
      ...form.client,
      state_code: india ? form.client.state_code || null : null,
      gstin: india ? form.client.gstin.trim() || null : null,
    },
    lines: form.lines.map(({ key, ...line }) => ({
      ...line,
      quantity: Number(line.quantity),
      ...(line.source === 'typed' ? { unit_price_inr: Number(line.unit_price_inr) } : {}),
    })),
  };
}

// What is still missing, in words. Everything else is checked by the server.
function missing(form) {
  const { client, lines } = form;
  if (!form.title.trim()) return 'Add a title.';
  if (!client.name.trim() || !client.address.trim() || !client.country.trim()) return "Add the client's name, address and country.";
  if (client.country.trim().toLowerCase() === 'india' && !client.state_code) return "Choose the client's state.";
  if (!lines.length) return 'Add at least one item.';
  if (lines.some((l) => !(Number(l.quantity) > 0))) return 'Every item needs a quantity above 0.';
  if (lines.some((l) => l.source === 'typed' && (!l.description.trim() || !l.unit.trim() || !(Number(l.unit_price_inr) > 0))))
    return 'Every typed item needs a name, a unit and a price.';
  if (!Number.isInteger(Number(form.term_months)) || Number(form.term_months) < 1) return 'Enter the term in whole months.';
  if (!form.valid_until) return 'Choose a valid-until date.';
  return null;
}

export default function QuoteEditor({ initial, quoteId, number, states, onClose, onSaved }) {
  const [form, setForm] = useState(initial);
  const [card, setCard] = useState(null);
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState('');
  const [attempt, setAttempt] = useState(0);

  const set = (changes) => setForm((f) => ({ ...f, ...changes }));
  const setClient = (changes) => setForm((f) => ({ ...f, client: { ...f.client, ...changes } }));
  const setLine = (key, changes) =>
    setForm((f) => ({ ...f, lines: f.lines.map((l) => (l.key === key ? { ...l, ...changes } : l)) }));

  // Without a rate card, items can still be typed in
  useEffect(() => {
    let current = true;
    api.getRateCard().then((res) => current && setCard(res)).catch(() => current && setCard({ gpus: [], services: [] }));
    return () => {
      current = false;
    };
  }, []);

  const todo = missing(form);
  const payload = useMemo(() => (todo ? null : payloadFrom(form)), [form, todo]);

  useEffect(() => {
    if (!payload) {
      setPreview(null);
      setError(null);
      return undefined;
    }
    let current = true; // an older answer never replaces a newer one
    const timer = window.setTimeout(() => {
      api
        .previewQuote(payload)
        .then((res) => {
          if (!current) return;
          setPreview(res);
          setError(null);
        })
        .catch((err) => {
          if (!current) return;
          setPreview(null);
          setError(err.message);
        });
    }, 250);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [payload, attempt]);

  const save = async (e) => {
    e.preventDefault();
    if (!payload) return;
    setBusy(true);
    try {
      onSaved(await api.saveQuote(payload, quoteId));
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const inIndia = form.client.country.trim().toLowerCase() === 'india';
  // Preview lines come back in the same order as the form's
  const priced = (index) => preview?.lines[index];

  return (
    <form onSubmit={save} className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <button type="button" onClick={onClose} className="flex items-center gap-1 text-xs text-muted hover:text-ivory">
            <ArrowLeft className="h-3.5 w-3.5" /> Back to quotes
          </button>
          <h1 className="mt-1 font-display text-2xl font-semibold text-ivory">{number ? `Edit ${number}` : 'New quote'}</h1>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="min-w-0 space-y-4 xl:col-span-8">
          <section className={PANEL}>
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-display text-sm font-semibold text-ivory">Client</h2>
              <button type="button" onClick={() => setClient(SAMPLE_CLIENT)} className={SMALL_BUTTON}>Fill in a sample client</button>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="Company name"><input className="atlas-input" maxLength={200} value={form.client.name} onChange={(e) => setClient({ name: e.target.value })} /></Field>
              <Field label="Address"><input className="atlas-input" maxLength={400} value={form.client.address} onChange={(e) => setClient({ address: e.target.value })} /></Field>
              <Field label="Country"><input className="atlas-input" maxLength={80} value={form.client.country} onChange={(e) => setClient({ country: e.target.value })} /></Field>
              {inIndia && (
                <>
                  <Field label="State">
                    <select className="atlas-input" value={form.client.state_code} onChange={(e) => setClient({ state_code: e.target.value })}>
                      <option value="">Choose a state</option>
                      {Object.entries(states)
                        .sort((a, b) => a[1].localeCompare(b[1]))
                        .map(([code, name]) => <option key={code} value={code}>{name}</option>)}
                    </select>
                  </Field>
                  <Field label="GSTIN (optional)"><input className="atlas-input font-mono uppercase" maxLength={15} value={form.client.gstin} onChange={(e) => setClient({ gstin: e.target.value })} /></Field>
                </>
              )}
              <Field label="Contact name (optional)"><input className="atlas-input" maxLength={100} value={form.client.contact_name} onChange={(e) => setClient({ contact_name: e.target.value })} /></Field>
              <Field label="Contact email (optional)"><input type="email" className="atlas-input" maxLength={200} value={form.client.contact_email} onChange={(e) => setClient({ contact_email: e.target.value })} /></Field>
            </div>
          </section>

          <section className={PANEL}>
            <h2 className="font-display text-sm font-semibold text-ivory">Quote</h2>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="col-span-2 sm:col-span-4">
                <Field label="Title"><input className="atlas-input" maxLength={160} placeholder="64 GPU training cluster" value={form.title} onChange={(e) => set({ title: e.target.value })} /></Field>
              </div>
              <Field label="Term in months"><input type="number" min="1" max="120" className="atlas-input font-mono" value={form.term_months} onChange={(e) => set({ term_months: e.target.value })} /></Field>
              <Field label="Discount %"><input type="number" min="0" max="50" step="0.01" className="atlas-input font-mono" value={form.discount_pct} onChange={(e) => set({ discount_pct: e.target.value })} /></Field>
              <div className="col-span-2">
                <Field label="Valid until"><input type="date" className="atlas-input font-mono" value={form.valid_until} onChange={(e) => set({ valid_until: e.target.value })} /></Field>
              </div>
            </div>
          </section>

          <section className={PANEL}>
            <h2 className="font-display text-sm font-semibold text-ivory">Items</h2>
            {form.lines.length === 0 && <p className="text-xs text-muted">No items yet. Choose one from the rate card, or type one in.</p>}
            <ul className="space-y-2">
              {form.lines.map((line, index) => (
                <li key={line.key} className="rounded-lg border border-hairline bg-obsidian p-3">
                  <div className="flex items-start gap-3">
                    <div className="min-w-0 flex-1">
                      {line.source === 'rate_card' ? (
                        <div className="flex flex-wrap items-end gap-3">
                          <div className="min-w-[10rem] flex-1 text-xs">
                            <div className="flex items-center gap-1.5 font-medium text-ivory">
                              {line.item} {priced(index)?.is_sample && <SampleTag />}
                            </div>
                            <div className="text-[11px] text-muted">
                              {priced(index)
                                ? `${formatInr(priced(index).unit_price_inr)} per ${priced(index).unit}, ${BILLING[priced(index).billing].toLowerCase()}`
                                : 'Price from the rate card'}
                            </div>
                          </div>
                          <div className="w-24"><Field label="Quantity"><input type="number" min="0" step="any" className="atlas-input font-mono" value={line.quantity} onChange={(e) => setLine(line.key, { quantity: e.target.value })} /></Field></div>
                        </div>
                      ) : (
                        <div className="grid grid-cols-2 gap-2 sm:grid-cols-6">
                          <div className="col-span-2 sm:col-span-4"><Field label="Item"><input className="atlas-input" maxLength={160} value={line.description} onChange={(e) => setLine(line.key, { description: e.target.value })} /></Field></div>
                          <div className="col-span-2"><Field label="Unit"><input className="atlas-input" maxLength={60} placeholder="GPU, server, TB" value={line.unit} onChange={(e) => setLine(line.key, { unit: e.target.value })} /></Field></div>
                          <div className="col-span-2">
                            <Field label="Billed">
                              <select className="atlas-input" value={line.billing} onChange={(e) => setLine(line.key, { billing: e.target.value })}>
                                {Object.entries(BILLING).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                              </select>
                            </Field>
                          </div>
                          <div className="col-span-1 sm:col-span-2"><Field label="Quantity"><input type="number" min="0" step="any" className="atlas-input font-mono" value={line.quantity} onChange={(e) => setLine(line.key, { quantity: e.target.value })} /></Field></div>
                          <div className="col-span-1 sm:col-span-2"><Field label="Price each (₹)"><input type="number" min="0" step="any" className="atlas-input font-mono" value={line.unit_price_inr} onChange={(e) => setLine(line.key, { unit_price_inr: e.target.value })} /></Field></div>
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      aria-label={`Remove ${line.item || line.description || 'item'}`}
                      onClick={() => set({ lines: form.lines.filter((l) => l.key !== line.key) })}
                      className="rounded border border-hairline p-1.5 text-muted hover:text-red-500"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  {priced(index) && (
                    <div className="mt-2 text-right font-mono text-xs tabular-nums text-ivory">
                      {formatMoney(priced(index).amount, preview.currency)}
                      <span className="font-sans text-muted">{priced(index).billing === 'one_time' ? ' once' : ' a month'}</span>
                    </div>
                  )}
                </li>
              ))}
            </ul>
            <div className="flex flex-wrap items-center gap-2">
              {card && card.gpus.length > 0 && (
                <>
                  <select aria-label="Rate card item" className="atlas-input !w-auto max-w-full" value={pick} onChange={(e) => setPick(e.target.value)}>
                    <option value="">Choose from the rate card</option>
                    <optgroup label="GPUs">{card.gpus.map((g) => <option key={g.gpu_label}>{g.gpu_label}</option>)}</optgroup>
                    <optgroup label="Services">{card.services.map((s) => <option key={s.name}>{s.name}</option>)}</optgroup>
                  </select>
                  <button
                    type="button"
                    disabled={!pick}
                    onClick={() => {
                      set({ lines: [...form.lines, withKey({ source: 'rate_card', item: pick, quantity: '1' })] });
                      setPick('');
                    }}
                    className={`${SMALL_BUTTON} disabled:opacity-50`}
                  >
                    <Plus className="h-3.5 w-3.5" /> Add
                  </button>
                </>
              )}
              <button type="button" onClick={() => set({ lines: [...form.lines, withKey(TYPED_LINE)] })} className={SMALL_BUTTON}>
                <Plus className="h-3.5 w-3.5" /> Type an item in
              </button>
            </div>
          </section>

          <section className={PANEL}>
            <Field label="Notes on the quote (optional)">
              <textarea rows={3} maxLength={2000} className="atlas-input !h-auto py-2" value={form.notes} onChange={(e) => set({ notes: e.target.value })} />
            </Field>
          </section>
        </div>

        <section aria-labelledby="quote-total" className={`${PANEL} self-start xl:sticky xl:top-0 xl:col-span-4`}>
          <h2 id="quote-total" className="flex items-center gap-2 font-display text-sm font-semibold text-ivory">
            Total {preview?.is_sample && <SampleTag />}
          </h2>
          {todo ? (
            <p className="text-xs text-muted">{todo}</p>
          ) : error ? (
            <LoadError message={error} onRetry={() => setAttempt((n) => n + 1)} />
          ) : !preview ? (
            <p role="status" className="text-xs text-muted">Working out the total...</p>
          ) : (
            <Totals q={preview} />
          )}
          <button disabled={busy || !preview} className="w-full rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50">
            {busy ? 'Saving...' : 'Save draft'}
          </button>
        </section>
      </div>
    </form>
  );
}

export function Totals({ q }) {
  const money = (v) => formatMoney(v, q.currency);
  const rows = [
    q.monthly > 0 && ['Each month', money(q.monthly)],
    q.one_time > 0 && ['One time', money(q.one_time)],
    [`${q.term_months}-month contract, before tax`, money(q.contract_subtotal)],
    ...q.first_invoice.taxes.map((t) => [`${t.name} on the first invoice, ${t.rate_pct}%`, money(t.amount)]),
    ['First invoice', money(q.first_invoice.total)],
  ].filter(Boolean);
  return (
    <div className="space-y-3 text-xs">
      <div>
        <div className="break-words font-mono text-xl font-semibold tabular-nums text-ivory">{money(q.contract_total)}</div>
        <div className="text-muted">Whole contract, {q.tax_kind === 'export' ? 'without GST (export)' : 'with GST'}</div>
      </div>
      <dl className="space-y-1.5 border-t border-hairline pt-2">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-3">
            <dt className="text-muted">{label}</dt>
            <dd className="shrink-0 font-mono tabular-nums text-ivory">{value}</dd>
          </div>
        ))}
      </dl>
      {q.currency === 'USD' && <p className="text-muted">Fixed at ₹{q.fx_usd_to_inr} per USD for the whole contract.</p>}
    </div>
  );
}

function Field({ label, children }) {
  return (
    <label className="block space-y-1 text-[11px] text-muted">
      <span>{label}</span>
      {children}
    </label>
  );
}
