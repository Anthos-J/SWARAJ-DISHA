import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { api } from '../api/client';
import { useAuth } from '../state/AuthContext';
import { formatDate, formatRate } from '../utils/formatters';
import LoadError from './LoadError';
import PortalPage from './PortalPage';

const AtlasApp = lazy(() => import('../AtlasShell'));

const STATUS_TEXT = { pending_review: 'Waiting for ESDS review', approved: 'Live on the atlas', rejected: 'Not accepted' };

function useLoad(fetcher) {
  const [state, setState] = useState({ data: null, error: null });
  const load = useCallback(() => {
    setState({ data: null, error: null });
    fetcher()
      .then((data) => setState({ data, error: null }))
      .catch((err) => setState({ data: null, error: err.message }));
  }, [fetcher]);
  useEffect(load, [load]);
  return { ...state, load };
}

function Card({ state, isEmpty, empty, children }) {
  return (
    <section className="rounded-2xl border border-hairline bg-panel p-5 text-sm shadow-sm">
      {state.error ? (
        <LoadError message={state.error} onRetry={state.load} />
      ) : !state.data ? (
        <p role="status" className="text-muted">Loading...</p>
      ) : isEmpty ? (
        <p className="text-muted">{empty}</p>
      ) : (
        children
      )}
    </section>
  );
}

function PartnerHome() {
  const auth = useAuth();
  const state = useLoad(api.listMySubmissions);
  const items = state.data?.submissions || [];
  return (
    <PortalPage title="Partner Portal" subtitle="Capacity you have offered to ESDS" auth={auth}>
      <a
        href="/partner-claim"
        className="inline-block rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover"
      >
        Submit capacity
      </a>
      <Card state={state} isEmpty={!items.length} empty="You have not submitted any capacity yet.">
        <ul className="divide-y divide-hairline">
          {items.map((s) => (
            <li key={s.submission_id} className="flex flex-wrap justify-between gap-2 py-3 first:pt-0 last:pb-0">
              <div>
                <div className="font-medium text-ivory">{s.site_name}</div>
                <div className="text-xs text-muted">
                  {s.available_gpu_count}× {s.available_gpu_model} · {formatRate(s.wholesale_usd_hr)} · sent{' '}
                  {formatDate(s.created_at)}
                </div>
              </div>
              <span className="text-xs text-ivory">{STATUS_TEXT[s.status] || s.status}</span>
            </li>
          ))}
        </ul>
      </Card>
    </PortalPage>
  );
}

function ClientHome() {
  const auth = useAuth();
  const state = useLoad(api.listClientDocuments);
  const [error, setError] = useState(null);
  const docs = state.data?.documents || [];
  const download = (doc) => {
    setError(null);
    api.downloadClientDocument(doc).catch((err) => setError(err.message));
  };
  return (
    <PortalPage title="Your files" subtitle="Files ESDS has shared with you" auth={auth}>
      {error && <p role="alert" className="text-xs text-red-800 dark:text-red-300">{error}</p>}
      <Card state={state} isEmpty={!docs.length} empty="ESDS has not shared any files with you yet.">
        <ul className="divide-y divide-hairline">
          {docs.map((d) => (
            <li key={d.document_id} className="flex flex-wrap items-center justify-between gap-2 py-3 first:pt-0 last:pb-0">
              <div>
                <div className="font-medium text-ivory">{d.title}</div>
                <div className="text-xs text-muted">Shared {formatDate(d.created_at)}</div>
              </div>
              <button
                type="button"
                onClick={() => download(d)}
                aria-label={`Download ${d.title}`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-hairline px-3 py-1.5 text-xs text-ivory hover:border-champagne"
              >
                <Download className="h-3.5 w-3.5" /> Download
              </button>
            </li>
          ))}
        </ul>
      </Card>
    </PortalPage>
  );
}

// Staff open the atlas. Partners and clients never download its code.
export default function HomePage() {
  const { isStaff, isPartner } = useAuth();
  if (isStaff) {
    return (
      <Suspense fallback={<div role="status" className="min-h-screen bg-obsidian p-8 text-sm text-muted">Loading SWARAJ DISHA...</div>}>
        <AtlasApp />
      </Suspense>
    );
  }
  return isPartner ? <PartnerHome /> : <ClientHome />;
}
