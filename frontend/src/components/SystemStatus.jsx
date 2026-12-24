import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2 } from 'lucide-react';
import { api } from '../api/client';
import { formatDate } from '../utils/formatters';
import LoadError from './LoadError';

const REFRESH_MS = 60_000;
const count = (n) => n.toLocaleString('en-IN');

function size(bytes) {
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

function Card({ title, rows }) {
  return (
    <section className="rounded-xl border border-hairline bg-panel p-4">
      <h3 className="text-sm font-semibold text-ivory">{title}</h3>
      <dl className="mt-3 space-y-2 text-xs">
        {rows.map(([name, value]) => (
          <div key={name} className="flex flex-wrap justify-between gap-x-4">
            <dt className="text-muted">{name}</dt>
            <dd className="font-medium text-ivory">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function backupRows(backup) {
  if (!backup) return [['Automatic backups', 'Not set up on this computer']];
  if (!backup.finished_at) return [['Last backup', 'None yet']];
  return [
    ['Last backup', formatDate(backup.finished_at, true)],
    ['Restore test', backup.restore_tested ? 'Passed' : 'Failed'],
    ['Size', backup.size_bytes ? size(backup.size_bytes) : '\u2014'],
  ];
}

export default function SystemStatus() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const latest = useRef(0);

  const load = useCallback(() => {
    const mine = ++latest.current;
    api
      .getSystemStatus()
      .then((res) => {
        if (mine !== latest.current) return;
        setData(res);
        setError(null);
      })
      .catch((err) => mine === latest.current && setError(err.message));
  }, []);
  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      clearInterval(timer);
      latest.current += 1;
    };
  }, [load]);

  if (error) return <LoadError message={error} onRetry={load} />;
  if (!data) return <p role="status" className="text-xs text-muted">Loading...</p>;

  const { alerts, database, last_hour: hour, disk } = data;
  return (
    <div className="space-y-4">
      {alerts.length > 0 ? (
        <ul role="alert" className="space-y-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-xs text-amber-800 dark:text-amber-300">
          {alerts.map((text) => (
            <li key={text} className="flex items-start gap-2">
              <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {text}
            </li>
          ))}
        </ul>
      ) : (
        <p className="flex items-center gap-2 text-xs text-ivory">
          <CheckCircle2 className="h-3.5 w-3.5 text-muted" aria-hidden="true" />
          Nothing needs attention.
        </p>
      )}
      <div className="grid gap-4 md:grid-cols-3">
        <Card
          title="Last hour"
          rows={[
            ['Requests', count(hour.requests)],
            ['Errors', count(hour.errors)],
            ['Slower than 5 seconds', count(hour.slow)],
            ['Running since', formatDate(data.started_at, true)],
          ]}
        />
        <Card
          title="Database"
          rows={[
            ['Type', database.kind],
            ['Size', size(database.size_bytes)],
            ['Answered in', `${count(database.answered_ms)} ms`],
            ['Free disk space', disk ? size(disk.free_bytes) : 'Unknown'],
            ...(data.signed_in_people === null ? [] : [['People signed in', count(data.signed_in_people)]]),
          ]}
        />
        <Card title="Backups" rows={backupRows(data.backup)} />
      </div>
    </div>
  );
}
