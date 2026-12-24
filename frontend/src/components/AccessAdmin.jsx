import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { useAuth } from '../state/AuthContext';
import { formatDate } from '../utils/formatters';
import LoadError from './LoadError';

const ROLE_LABELS = {
  presales: 'Presales',
  ops_admin: 'Ops Admin',
  partner: 'Partner',
  client_viewer: 'Client Viewer',
};

const ACTION_LABELS = {
  sign_in: 'Signed in',
  submit_capacity: 'Submitted capacity',
  approve_submission: 'Approved a submission',
  publish_overlay: 'Published live capacity',
  reject_submission: 'Rejected a submission',
  remove_overlay: 'Removed live capacity',
  create_rfq: 'Sent an RFQ',
  close_rfq: 'Closed an RFQ',
  revoke_supplier_link: 'Withdrew a supplier link',
  renew_supplier_link: 'Renewed a supplier link',
  export_boq: 'Exported a BoQ',
  export_proposal: 'Exported a proposal',
  share_document: 'Shared a file with a client',
  download_document: 'Downloaded a shared file',
  revoke_document: 'Stopped sharing a file',
  change_market_source: 'Changed a market data source',
  decide_market_changes: 'Decided market data changes',
  publish_atlas_version: 'Published a data version',
  use_atlas_version: 'Switched the data version',
  update_person: 'Changed a person\u2019s access',
};

const th = 'px-3 py-2 text-left text-[10px] font-semibold uppercase tracking-wider text-muted';
const td = 'px-3 py-2.5 align-top';

export function PeoplePanel() {
  const { user } = useAuth();
  const { showToast } = useAtlas();
  const [people, setPeople] = useState(null);
  const [providers, setProviders] = useState([]);
  const [error, setError] = useState(null);

  const load = useCallback(() => {
    setError(null);
    Promise.all([api.listPeople(), api.getProviders({ matchable_only: 'true' })])
      .then(([p, v]) => {
        setPeople(p.people);
        setProviders(v.providers || []);
      })
      .catch((err) => setError(err.message));
  }, []);
  useEffect(load, [load]);

  const update = async (person, changes) => {
    try {
      await api.updatePerson(person.user_id, {
        provider_id: person.provider_id,
        is_disabled: person.is_disabled,
        ...changes,
      });
      showToast(`Updated ${person.name}`, 'success');
    } catch (err) {
      showToast(err.message, 'warn');
    }
    load();
  };

  if (error) return <LoadError message={error} onRetry={load} />;
  if (!people) return <p role="status" className="text-xs text-muted">Loading...</p>;
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        People appear here after their first sign-in. Roles are set at your identity provider and update at the next
        sign-in.
      </p>
      <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
        <table className="w-full text-xs">
          <thead className="border-b border-hairline">
            <tr>
              <th className={th}>Person</th>
              <th className={th}>Roles</th>
              <th className={th}>Partner provider</th>
              <th className={th}>Last sign-in</th>
              <th className={th}>Access</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/60">
            {people.map((p) => (
              <tr key={p.user_id}>
                <td className={td}>
                  <div className="font-medium text-ivory">{p.name}</div>
                  <div className="text-muted">{p.email || 'No email given'}</div>
                </td>
                <td className={`${td} text-ivory`}>{p.roles.map((r) => ROLE_LABELS[r] || r).join(', ')}</td>
                <td className={td}>
                  {p.roles.includes('partner') ? (
                    <select
                      aria-label={`Provider for ${p.name}`}
                      value={p.provider_id || ''}
                      disabled={p.user_id === user.user_id}
                      onChange={(e) => update(p, { provider_id: e.target.value || null })}
                      className="max-w-[240px] rounded-lg border border-hairline bg-obsidian px-2 py-1 text-ivory"
                    >
                      <option value="">Not linked</option>
                      {p.provider_id && !providers.some((v) => v.provider_id === p.provider_id) && (
                        <option value={p.provider_id}>{p.provider_id}</option>
                      )}
                      {providers.map((v) => (
                        <option key={v.provider_id} value={v.provider_id}>
                          {v.provider_name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <span className="text-muted">—</span>
                  )}
                </td>
                <td className={`${td} text-muted`}>{formatDate(p.last_login_at, true)}</td>
                <td className={td}>
                  {p.user_id === user.user_id ? (
                    <span className="text-muted">You</span>
                  ) : (
                    <button
                      onClick={() => update(p, { is_disabled: !p.is_disabled })}
                      className="rounded-lg border border-hairline px-2.5 py-1 text-ivory hover:border-champagne"
                    >
                      {p.is_disabled ? 'Turn on' : 'Turn off'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function detailText(detail) {
  return Object.entries(detail)
    .filter(([, v]) => v !== null && v !== false)
    .map(([k, v]) => `${k.replaceAll('_', ' ')}: ${v === true ? 'yes' : v}`)
    .join(' · ');
}

export function AuditLogPanel() {
  const [entries, setEntries] = useState(null);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback((beforeId) => {
    setError(null);
    api
      .getAuditLog(beforeId)
      .then(({ entries: page }) => {
        setEntries((prev) => (beforeId ? [...(prev || []), ...page] : page));
        setHasMore(page.length === 100);
      })
      .catch((err) => setError(err.message));
  }, []);
  useEffect(() => load(), [load]);

  if (error) return <LoadError message={error} onRetry={() => load()} />;
  if (!entries) return <p role="status" className="text-xs text-muted">Loading...</p>;
  if (!entries.length) return <p className="text-xs text-muted">Nothing has been recorded yet.</p>;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-xl border border-hairline bg-panel">
        <table className="w-full text-xs">
          <thead className="border-b border-hairline">
            <tr>
              <th className={th}>Time</th>
              <th className={th}>Person</th>
              <th className={th}>Action</th>
              <th className={th}>Details</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-hairline/60">
            {entries.map((e) => (
              <tr key={e.audit_id}>
                <td className={`${td} whitespace-nowrap text-muted`}>{formatDate(e.at, true)}</td>
                <td className={`${td} text-ivory`}>{e.actor_name}</td>
                <td className={`${td} text-ivory`}>{ACTION_LABELS[e.action] || e.action}</td>
                <td className={`${td} text-muted`}>
                  {e.target_id && <span className="font-mono">{e.target_id} </span>}
                  {detailText(e.detail)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {hasMore && (
        <button
          onClick={() => load(entries[entries.length - 1].audit_id)}
          className="rounded-lg border border-hairline bg-panel px-3 py-1.5 text-xs text-ivory hover:border-champagne"
        >
          Show older entries
        </button>
      )}
    </div>
  );
}
