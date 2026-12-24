import React, { useCallback, useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { api } from '../api/client';
import { formatDate } from '../utils/formatters';
import Dialog from './Dialog';
import LoadError from './LoadError';

const field = 'w-full rounded-lg border border-hairline bg-obsidian px-3 py-2 text-xs text-ivory';

// Shares a fixed, client-safe copy. The server builds the file and leaves out margin and partner names.
// Pass `quote` to share that quote, or `proposal` and `boq` to let the person choose.
export default function ShareDialog({ proposal, boq, quote, onClose, showToast }) {
  const [clients, setClients] = useState(null);
  const [documents, setDocuments] = useState([]);
  const [error, setError] = useState(null);
  const [form, setForm] = useState({
    user_id: '',
    kind: 'proposal',
    title: quote ? `Quote ${quote.number}` : 'AI factory proposal',
  });
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setError(null);
    Promise.all([api.listClientRecipients(), api.listClientDocuments()])
      .then(([r, d]) => {
        setClients(r.recipients);
        setDocuments(d.documents.filter((x) => !x.revoked_at));
      })
      .catch((err) => setError(err.message));
  }, []);
  useEffect(load, [load]);

  const run = async (action, message) => {
    setBusy(true);
    try {
      await action();
      showToast(message, 'success');
      load();
    } catch (err) {
      showToast(err.message, 'warn');
    } finally {
      setBusy(false);
    }
  };

  const submit = (e) => {
    e.preventDefault();
    const client = clients.find((c) => c.user_id === form.user_id);
    run(
      () =>
        api.shareClientDocument({
          user_id: form.user_id,
          title: form.title.trim(),
          ...(quote ? { quote_id: quote.quote_id } : form.kind === 'proposal' ? { proposal } : { boq }),
        }),
      `Shared with ${client.name}`
    );
  };

  return (
    <Dialog labelledBy="share-title" onClose={onClose} className="max-w-lg">
      <div className="max-h-[80vh] space-y-4 overflow-y-auto p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 id="share-title" className="font-display text-base font-semibold text-ivory">Share with a client</h2>
            <p className="text-xs text-muted">The client gets a fixed copy without margin or partner names.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded p-1 text-muted hover:text-ivory">
            <X className="h-4 w-4" />
          </button>
        </div>

        {error ? (
          <LoadError message={error} onRetry={load} />
        ) : !clients ? (
          <p role="status" className="text-xs text-muted">Loading...</p>
        ) : !clients.length ? (
          <p className="text-xs text-muted">No client has signed in yet. A client must sign in once before you can share a file.</p>
        ) : (
          <form onSubmit={submit} className="space-y-3">
            <label className="block space-y-1 text-xs text-muted">
              <span>Client</span>
              <select
                required
                value={form.user_id}
                onChange={(e) => setForm((f) => ({ ...f, user_id: e.target.value }))}
                className={field}
              >
                <option value="" disabled>Choose a client</option>
                {clients.map((c) => (
                  <option key={c.user_id} value={c.user_id}>
                    {c.name}{c.email ? ` (${c.email})` : ''}
                  </option>
                ))}
              </select>
            </label>
            {!quote && <label className="block space-y-1 text-xs text-muted">
              <span>File</span>
              <select
                value={form.kind}
                onChange={(e) =>
                  setForm((f) => ({
                    ...f,
                    kind: e.target.value,
                    title: e.target.value === 'proposal' ? 'AI factory proposal' : 'Bill of quantities',
                  }))
                }
                className={field}
              >
                <option value="proposal">Executive proposal (PDF)</option>
                <option value="boq">Commercial BoQ (Excel)</option>
              </select>
            </label>}
            <label className="block space-y-1 text-xs text-muted">
              <span>Title the client sees</span>
              <input
                required
                maxLength={160}
                value={form.title}
                onChange={(e) => setForm((f) => ({ ...f, title: e.target.value }))}
                className={field}
              />
            </label>
            <button
              disabled={busy}
              className="rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50"
            >
              {busy ? 'Working...' : 'Share file'}
            </button>
          </form>
        )}

        {documents.length > 0 && (
          <div className="border-t border-hairline pt-3">
            <h3 className="text-xs font-semibold text-ivory">Shared now</h3>
            <ul className="divide-y divide-hairline">
              {documents.map((d) => (
                <li key={d.document_id} className="flex items-center justify-between gap-2 py-2 text-xs">
                  <span className="text-muted">
                    <span className="text-ivory">{d.title}</span> · {d.shared_with} · {formatDate(d.created_at)}
                  </span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => run(() => api.revokeClientDocument(d.document_id), 'Stopped sharing the file')}
                    className="shrink-0 rounded border border-hairline px-2 py-1 text-ivory hover:border-champagne"
                  >
                    Stop sharing
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Dialog>
  );
}
