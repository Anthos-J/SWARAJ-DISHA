import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, Plus } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import { formatDate, formatMoney } from '../utils/formatters';
import Dialog from './Dialog';
import LoadError from './LoadError';
import QuoteEditor, { Totals, formFromQuote, formFromSeed } from './QuoteEditor';
import SampleTag from './SampleTag';
import ShareDialog from './ShareDialog';

const TABS = [
  ['quotes', 'Quotes'],
  ['contracts', 'Contracts'],
  ['invoices', 'Invoices'],
  ['outbox', 'Software links'],
];
const PRIMARY = 'rounded-lg bg-ctaBg px-3 py-1.5 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50';
const PLAIN = 'rounded-lg border border-hairline px-3 py-1.5 text-xs font-medium text-ivory hover:border-champagne disabled:opacity-50';

const BLUE = 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200';
const AMBER = 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200';
const RED = 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300';
const GREY = 'border-hairline bg-obsidian text-muted';
const STATUS = {
  draft: ['Draft', GREY],
  approved: ['Approved', BLUE],
  accepted: ['Accepted', BLUE],
  declined: ['Declined', GREY],
  expired: ['Expired', RED],
  awaiting_signature: ['Waiting for signature', AMBER],
  active: ['Active', BLUE],
  cancelled: ['Cancelled', GREY],
  overdue: ['Overdue', RED],
  paid: ['Paid', BLUE],
  void: ['Void', GREY],
};
const EVENTS = {
  quote_approved: 'Quote approved',
  contract_signed: 'Contract signed',
  invoice_approved: 'Invoice approved',
};
const SYSTEMS = { crm: 'Sales software (CRM)', erp: 'Accounts software (ERP)' };

export default function SalesBilling() {
  const { showToast, quoteSeed, setQuoteSeed } = useAtlas();
  const { isOps, isDemo } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [tab, setTab] = useState('quotes');
  const [editing, setEditing] = useState(null); // { form, quoteId, number }
  const [step, setStep] = useState(null);
  const [sharing, setSharing] = useState(null);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);

  const load = useCallback(() => {
    const mine = ++request.current;
    setError(null);
    return api
      .getSales()
      .then((res) => mine === request.current && setData(res))
      .catch((err) => mine === request.current && setError(err.message));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  // Arriving from the Rate Card opens a quote that is already filled in
  useEffect(() => {
    if (!data || !quoteSeed) return;
    setEditing({ form: formFromSeed(quoteSeed, data.today) });
    setQuoteSeed(null);
  }, [data, quoteSeed, setQuoteSeed]);

  if (error && !data) {
    return (
      <div className="flex h-full items-center justify-center bg-obsidian text-center">
        <LoadError message={error} onRetry={load} />
      </div>
    );
  }
  if (!data) {
    return (
      <div role="status" className="flex h-full items-center justify-center bg-obsidian text-sm text-muted">Loading sales...</div>
    );
  }

  const act = async (action, message, nextTab) => {
    setBusy(true);
    try {
      await action();
      showToast(message, 'success');
      setStep(null);
      if (nextTab) setTab(nextTab);
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      await load(); // also after a refusal, so the page shows what changed
      setBusy(false);
    }
  };
  const run = (kind, id, name, message) => act(() => api.salesStep(kind, id, name), message);
  const pdf = (kind, id, number) => api.downloadSalesPdf(kind, id, number).catch((err) => showToast(err.message, 'warn'));

  if (editing) {
    return (
      <div className="h-full overflow-y-auto bg-obsidian p-4 pb-12 lg:p-6 lg:pb-12">
        <QuoteEditor
          key={editing.quoteId || 'new'}
          initial={editing.form}
          quoteId={editing.quoteId}
          number={editing.number}
          states={data.states}
          onClose={() => setEditing(null)}
          onSaved={(q) => {
            showToast(`Saved ${q.number}`, 'success');
            setEditing(null);
            setTab('quotes');
            load();
          }}
        />
      </div>
    );
  }

  const clientOf = (x) => x.content.client.name;
  const askStart = (q) =>
    setStep({
      title: 'The client accepted',
      text: `This turns ${q.number} into a contract. Nothing needs to be typed again.`,
      fields: [{ name: 'start_date', label: 'Contract starts on', type: 'date', value: data.today }],
      button: 'Create contract',
      go: (v) => act(() => api.salesStep('quotes', q.quote_id, 'accept', v), 'Contract created', 'contracts'),
    });
  const askSign = (c) =>
    setStep({
      title: 'Record the signature',
      text: 'This app does not sign anything. Record a contract that was signed on paper or in e-sign software.',
      fields: [
        { name: 'signer_name', label: 'Who signed for the client' },
        { name: 'signed_on', label: 'Signed on', type: 'date', value: data.today },
        { name: 'reference', label: 'Where the signed copy is' },
      ],
      button: 'Record signature',
      go: (v) => act(() => api.salesStep('contracts', c.contract_id, 'sign', v), 'Contract is active'),
    });
  const askPaid = (i) =>
    setStep({
      title: `Record payment of ${i.number}`,
      fields: [
        { name: 'paid_on', label: 'Paid on', type: 'date', value: data.today },
        { name: 'reference', label: 'Bank reference' },
      ],
      button: 'Record payment',
      go: (v) => act(() => api.salesStep('invoices', i.invoice_id, 'paid', v), 'Payment recorded'),
    });
  const askCancel = (c) =>
    setStep({
      title: `Cancel ${c.number}?`,
      text: 'No more invoices can be made, and draft invoices become void. Approved invoices stay. This cannot be undone.',
      button: 'Cancel contract',
      go: () => run('contracts', c.contract_id, 'cancel', 'Contract cancelled'),
    });

  const quoteCard = (q) => (
    <Card key={q.quote_id} number={q.number} name={clientOf(q)} title={q.content.title} item={q} status={q.is_expired ? 'expired' : q.status}
      facts={[`${q.content.term_months} months`, `valid until ${formatDate(q.content.valid_until)}`, `edited by ${q.edited_by}`, q.approved_by && `approved by ${q.approved_by}`]}
    >
      {q.status === 'draft' && isOps && !q.is_expired && <button disabled={busy} className={PRIMARY} onClick={() => run('quotes', q.quote_id, 'approve', 'Quote approved')}>Approve</button>}
      {q.status === 'draft' && <button className={PLAIN} onClick={() => setEditing({ form: formFromQuote(q), quoteId: q.quote_id, number: q.number })}>Edit</button>}
      {q.status === 'approved' && !q.is_expired && <button className={PRIMARY} onClick={() => askStart(q)}>Client accepted</button>}
      {q.status === 'approved' && <button disabled={busy} className={PLAIN} onClick={() => run('quotes', q.quote_id, 'decline', 'Marked as declined')}>Client declined</button>}
      {['approved', 'declined'].includes(q.status) && <button disabled={busy} className={PLAIN} onClick={() => run('quotes', q.quote_id, 'reopen', 'Quote is a draft again')}>Reopen</button>}
      {!isDemo && ['approved', 'accepted'].includes(q.status) && !q.is_expired && !q.content.is_sample && <button className={PLAIN} onClick={() => setSharing(q)}>Share with client</button>}
      <button className={PLAIN} onClick={() => pdf('quotes', q.quote_id, q.number)}>PDF</button>
    </Card>
  );
  const contractCard = (c) => (
    <Card key={c.contract_id} number={c.number} name={clientOf(c)} title={c.content.title} item={c} status={c.status}
      facts={[
        `${formatDate(c.start_date)} to ${formatDate(c.end_date)}`,
        `from ${c.content.quote_number}`,
        c.signed_on && `signed by ${c.signer_name} on ${formatDate(c.signed_on)} (${c.signature_reference})`,
        c.next_period && `next invoice: month ${c.next_period.period_no} of ${c.content.invoice_count}, ${formatDate(c.next_period.period_start)}`,
        c.status === 'active' && !c.next_period && 'all invoices prepared',
      ]}
    >
      {isOps && c.status === 'awaiting_signature' && <button className={PRIMARY} onClick={() => askSign(c)}>Record signature</button>}
      {isOps && c.next_period && (
        <button disabled={busy} className={PRIMARY}
          onClick={() => act(() => api.salesStep('contracts', c.contract_id, 'invoices', { period_no: c.next_period.period_no }), 'Draft invoice prepared', 'invoices')}>
          Prepare next invoice
        </button>
      )}
      <button className={PLAIN} onClick={() => pdf('contracts', c.contract_id, c.number)}>Summary PDF</button>
      {isOps && c.status !== 'cancelled' && <button className={PLAIN} onClick={() => askCancel(c)}>Cancel contract</button>}
    </Card>
  );
  const invoiceCard = (i) => (
    <Card key={i.invoice_id} number={i.number} name={clientOf(i)} title={`Month ${i.period_no} of ${i.content.contract_number}`} item={i} status={i.is_overdue ? 'overdue' : i.status}
      facts={[
        `${formatDate(i.period_start)} to ${formatDate(i.period_end)}`,
        `due ${formatDate(i.due_date)}`,
        i.approved_by && `approved by ${i.approved_by}`,
        i.paid_on && `paid ${formatDate(i.paid_on)} (${i.payment_reference})`,
      ]}
    >
      {isOps && i.status === 'draft' && <button disabled={busy} className={PRIMARY} onClick={() => run('invoices', i.invoice_id, 'approve', 'Invoice approved')}>Approve</button>}
      {isOps && i.status === 'approved' && <button className={PRIMARY} onClick={() => askPaid(i)}>Record payment</button>}
      <button className={PLAIN} onClick={() => pdf('invoices', i.invoice_id, i.number)}>PDF</button>
      {isOps && i.status === 'draft' && <button disabled={busy} className={PLAIN} onClick={() => run('invoices', i.invoice_id, 'void', 'Draft voided')}>Void</button>}
    </Card>
  );

  const lists = {
    quotes: [data.quotes, quoteCard, 'No quotes yet. Start with New quote, or price a need on the Rate Card.'],
    contracts: [data.contracts, contractCard, 'No contracts yet. A quote becomes a contract when the client accepts it.'],
    invoices: [data.invoices, invoiceCard, 'No invoices yet. Sign a contract, then prepare its first invoice.'],
    outbox: [data.outbox, (o) => <OutboxRow key={o.outbox_id} row={o} />, 'Nothing yet. Approving a quote adds the first record.'],
  };
  const [items, render, empty] = lists[tab];

  return (
    <div className="h-full space-y-4 overflow-y-auto bg-obsidian p-4 pb-12 lg:p-6 lg:pb-12">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-display text-2xl font-semibold text-ivory">Sales &amp; Billing</h1>
          <p className="mt-1 text-xs text-muted">Quote, then contract, then draft GST invoices.</p>
        </div>
        <button className={`${PRIMARY} flex items-center gap-1.5 !py-2`} onClick={() => setEditing({ form: formFromSeed(null, data.today) })}>
          <Plus className="h-3.5 w-3.5" /> New quote
        </button>
      </div>

      <div className="flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2.5 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
        <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
        <p>
          <strong>Use sample clients only.</strong> Do not enter real client details yet. Invoices here are drafts, not tax
          invoices, and ESDS finance has not approved the tax rules.
        </p>
      </div>

      <div role="group" aria-label="Show" className="flex max-w-full gap-1 overflow-x-auto rounded-lg border border-hairline bg-panel p-1 sm:w-fit">
        {TABS.map(([id, label]) => (
          <button key={id} aria-pressed={tab === id} onClick={() => setTab(id)}
            className={`whitespace-nowrap rounded-md px-3 py-1.5 text-xs font-medium ${tab === id ? 'bg-ctaBg text-ctaFg' : 'text-muted hover:text-ivory'}`}>
            {label}{id !== 'outbox' && ` (${data[id].length})`}
          </button>
        ))}
      </div>

      {error && <p role="alert" className="text-xs text-red-700 dark:text-red-300">Could not refresh: {error}</p>}
      {tab === 'outbox' && (
        <p className="text-xs text-muted">
          What the app would send to ESDS's own software. <strong className="text-ivory">Nothing has been sent.</strong> A real link
          can be added when ESDS says which software it uses.
        </p>
      )}
      {items.length === 0 ? (
        <p className="rounded-xl border border-dashed border-hairline bg-panel p-8 text-center text-xs text-muted">{empty}</p>
      ) : (
        <ul className="space-y-3">{items.map(render)}</ul>
      )}

      {step && <StepDialog step={step} busy={busy} onClose={() => setStep(null)} />}
      {sharing && <ShareDialog quote={sharing} showToast={showToast} onClose={() => setSharing(null)} />}
    </div>
  );
}

function Card({ number, name, title, item, status, facts, children }) {
  const { content } = item;
  const [label, tone] = STATUS[status];
  const isInvoice = 'invoice_id' in item;
  return (
    <li className="rounded-xl border border-hairline bg-panel p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1 basis-64">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs font-semibold text-ivory">{number}</span>
            <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${tone}`}>{label}</span>
            {content.is_sample && <SampleTag />}
          </div>
          <div className="mt-1 break-words text-sm font-medium text-ivory">{name}</div>
          <div className="break-words text-xs text-muted">{title}</div>
          <div className="mt-1 break-words text-[11px] text-muted">{facts.filter(Boolean).join(' · ')}</div>
        </div>
        <div className="sm:text-right">
          <div className="font-mono text-base font-semibold tabular-nums text-ivory">
            {formatMoney(isInvoice ? content.total : content.contract_total, content.currency)}
          </div>
          <div className="text-[11px] text-muted">
            {isInvoice ? 'invoice total' : 'whole contract'}{content.tax_kind === 'export' ? ', no GST' : ', with GST'}
          </div>
        </div>
      </div>
      <details className="mt-3 text-xs">
        <summary className="cursor-pointer text-muted hover:text-ivory">Items and totals</summary>
        <div className="mt-2 grid gap-4 rounded-lg border border-hairline bg-obsidian p-3 md:grid-cols-2">
          <dl className="space-y-1.5">
            {content.lines.map((l, n) => (
              <div key={n} className="flex justify-between gap-3">
                <dt className="min-w-0 break-words text-muted">{l.description} × {l.quantity.toLocaleString('en-IN')}</dt>
                <dd className="shrink-0 font-mono tabular-nums text-ivory">
                  {formatMoney(l.amount, content.currency)}{l.billing === 'one_time' ? '' : '/mo'}
                </dd>
              </div>
            ))}
          </dl>
          {isInvoice ? (
            <dl className="space-y-1.5">
              {[['Before tax', content.subtotal], ...content.taxes.map((t) => [`${t.name} ${t.rate_pct}%`, t.amount]), ['Total', content.total]].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3">
                  <dt className="text-muted">{k}</dt>
                  <dd className="font-mono tabular-nums text-ivory">{formatMoney(v, content.currency)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <Totals q={content} />
          )}
        </div>
      </details>
      <div className="mt-3 flex flex-wrap gap-2">{children}</div>
    </li>
  );
}

function OutboxRow({ row }) {
  return (
    <li className="rounded-xl border border-hairline bg-panel p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-ivory">{EVENTS[row.event] || row.event}</span>
        <span className="font-mono text-muted">{row.target_id}</span>
        <span className="text-muted">for {SYSTEMS[row.system]} · {formatDate(row.created_at, true)}</span>
        <span className={`rounded border px-1.5 py-0.5 text-[10px] font-medium ${GREY}`}>Not sent</span>
      </div>
      <details className="mt-2">
        <summary className="cursor-pointer text-muted hover:text-ivory">Show the data</summary>
        <pre className="mt-2 overflow-x-auto rounded-lg bg-obsidian p-3 font-mono text-[11px] text-ivory">{JSON.stringify(row.payload, null, 2)}</pre>
      </details>
    </li>
  );
}

function StepDialog({ step, busy, onClose }) {
  const fields = step.fields || [];
  const [values, setValues] = useState(Object.fromEntries(fields.map((f) => [f.name, f.value || ''])));
  return (
    <Dialog labelledBy="step-title" onClose={onClose} className="max-w-md">
      <form
        className="space-y-4 p-5"
        onSubmit={(e) => {
          e.preventDefault();
          step.go(values);
        }}
      >
        <h2 id="step-title" className="font-display text-base font-semibold text-ivory">{step.title}</h2>
        {step.text && <p className="text-xs text-muted">{step.text}</p>}
        {fields.map((f) => (
          <label key={f.name} className="block space-y-1 text-xs text-muted">
            <span>{f.label}</span>
            <input required type={f.type || 'text'} maxLength={120} className="atlas-input" value={values[f.name]}
              onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))} />
          </label>
        ))}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className={PLAIN}>Go back</button>
          <button disabled={busy} className={PRIMARY}>{step.button}</button>
        </div>
      </form>
    </Dialog>
  );
}
