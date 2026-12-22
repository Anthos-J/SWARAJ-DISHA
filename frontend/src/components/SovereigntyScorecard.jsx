import React, { useEffect, useMemo, useState } from 'react';
import { ExternalLink, ListPlus, ShieldCheck } from 'lucide-react';
import { api } from '../api/client';

const BASE_TARGETS = ['India', 'EU/EEA', 'United Arab Emirates', 'Saudi Arabia'];
const SECTORS = [
  ['general', 'General enterprise'],
  ['bfsi', 'Banking & financial services'],
  ['government', 'Government'],
];

// Blue, amber and red: green stays reserved for ESDS. The band name is always written out too.
const BAND_STYLES = {
  Pass: {
    bar: 'bg-sky-600 dark:bg-sky-400',
    chip: 'border-sky-300 bg-sky-50 text-sky-900 dark:border-sky-500/40 dark:bg-sky-500/10 dark:text-sky-200',
  },
  Conditional: {
    bar: 'bg-amber-500 dark:bg-amber-400',
    chip: 'border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200',
  },
  Gap: {
    bar: 'bg-red-600 dark:bg-red-400',
    chip: 'border-red-300 bg-red-50 text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300',
  },
};

/** Residency and sector a brief implies; used to prefill the selectors. */
export function sovereigntyDefaults(brief) {
  const tags = (brief?.compliance_required || []).map((t) => t.trim().toLowerCase());
  const has = (...names) => names.some((n) => tags.includes(n));
  let sector = 'general';
  if (has('rbi', 'sebi', 'irdai', 'bfsi', 'bfsi_community_cloud')) sector = 'bfsi';
  else if (has('stqc', 'govt_psu')) sector = 'government';
  return { target: brief?.residency_country || 'India', sector, wrapper: false };
}

export default function SovereigntyScorecard({ facilityIds, splitPlan, settings, onChange, onAddToRfq }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const { target, sector, wrapper } = settings;
  const idsKey = facilityIds.join(',');
  const trainingId = splitPlan?.training_leg?.facility_id || null;
  const inferenceId = splitPlan?.inference_leg?.facility_id || null;

  const targets = useMemo(
    () => (BASE_TARGETS.includes(target) ? BASE_TARGETS : [target, ...BASE_TARGETS]),
    [target]
  );

  useEffect(() => {
    if (!idsKey) {
      setData(null);
      setError(null);
      return undefined;
    }
    let cancelled = false;
    setLoading(true);
    api
      .getSovereigntyScorecard({
        facility_ids: idsKey.split(','),
        target_residency: target,
        sector,
        include_esds_wrapper: wrapper,
        split_training_facility_id: trainingId,
        split_inference_facility_id: inferenceId,
      })
      .then((res) => {
        if (cancelled) return;
        setData(res);
        setError(null);
      })
      .catch((err) => {
        if (cancelled) return;
        setData(null);
        setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [idsKey, target, sector, wrapper, trainingId, inferenceId]);

  const selectClass = 'h-9 rounded-lg border border-hairline bg-obsidian px-2.5 text-xs text-ivory';

  return (
    <section className="rounded-xl border border-hairline bg-panel p-4 space-y-4" aria-label="Sovereignty scorecard">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-1.5 font-display text-base font-semibold text-ivory">
            <ShieldCheck className="h-4 w-4 text-champagne" /> Sovereignty scorecard
          </h2>
          <p className="mt-0.5 text-[11px] text-muted">
            Can this data legally and safely be hosted here? Pass is 80 or more, Conditional 55 to 79, Gap below 55.
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-[11px] text-muted">
            Data must stay in
            <select value={target} onChange={(e) => onChange({ target: e.target.value })} className={selectClass}>
              {targets.map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-muted">
            Sector
            <select value={sector} onChange={(e) => onChange({ sector: e.target.value })} className={selectClass}>
              {SECTORS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="flex h-9 cursor-pointer items-center gap-2 text-xs text-ivory">
            <input
              type="checkbox"
              checked={wrapper}
              onChange={(e) => onChange({ wrapper: e.target.checked })}
              className="accent-emerald-600"
            />
            Add ESDS control plane and INR billing
          </label>
        </div>
      </div>

      {!idsKey ? (
        <p className="py-6 text-center text-xs text-muted">Shortlist a site to see its scorecard.</p>
      ) : error ? (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
          Could not score the shortlist: {error}
        </div>
      ) : !data ? (
        <p className="py-6 text-center text-xs text-muted">Scoring shortlisted sites...</p>
      ) : (
        <div className={`space-y-4 ${loading ? 'opacity-60' : ''}`}>
          <div className="overflow-x-auto pb-1">
            <div
              className="grid gap-3"
              style={{ gridTemplateColumns: `repeat(${data.sites.length}, minmax(215px, 1fr))` }}
            >
              {data.sites.map((site) => (
                <SiteColumn key={site.facility_id} site={site} />
              ))}
            </div>
          </div>

          {data.split_plan && (
            <div className="rounded-lg border border-hairline bg-obsidian/60 p-3 text-xs">
              <div className="font-semibold text-ivory">Split plan</div>
              <p className="mt-0.5 text-amber-800 dark:text-amber-200">{data.split_plan.label}</p>
              <div className="mt-2 flex flex-wrap gap-x-6 gap-y-2">
                {[['Training', data.split_plan.training], ['Live service', data.split_plan.inference]].map(([role, s]) => (
                  <div key={role} className="flex flex-wrap items-center gap-2 text-ivory">
                    <span className="text-muted">{role}:</span> {s.site_name} ({s.country})
                    <BandChip band={s.overall_band} score={s.overall_score} />
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <div className="rounded-lg border border-hairline bg-obsidian/60 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-semibold text-ivory">Questions for suppliers ({data.rfq_checklist.length})</h3>
                <button
                  onClick={() => onAddToRfq(data.rfq_checklist)}
                  className="inline-flex items-center gap-1.5 rounded border border-champagne/40 bg-champagne/10 px-2.5 py-1 text-[11px] font-medium text-champagne hover:bg-champagne/20"
                >
                  <ListPlus className="h-3.5 w-3.5" /> Add to RFQ
                </button>
              </div>
              <ul className="mt-2 list-disc space-y-1 pl-4 text-[11px] text-muted">
                {data.rfq_checklist.map((q) => (
                  <li key={q}>{q}</li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-hairline bg-obsidian/60 p-3">
              <h3 className="text-xs font-semibold text-ivory">Rules considered</h3>
              {data.citations.length === 0 ? (
                <p className="mt-2 text-[11px] text-muted">
                  No rules are on file for {data.target_residency} yet. Ask the supplier and your legal team.
                </p>
              ) : (
                <ul className="mt-2 space-y-2 text-[11px] text-muted">
                  {data.citations.map((c) => (
                    <li key={c.id}>
                      <a
                        href={c.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-medium text-ivory underline decoration-hairline underline-offset-2 hover:decoration-champagne"
                      >
                        {c.title} <ExternalLink className="h-3 w-3" />
                      </a>
                      <div>{c.claim}</div>
                      <div>
                        Checked {c.date_checked}. {c.approver ? `Approved by ${c.approver}.` : 'Awaiting ESDS approval.'}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          <p className="text-[11px] text-muted">
            {data.disclaimer} Compliance claims are as listed publicly; no certificate has been checked.
          </p>
        </div>
      )}
    </section>
  );
}

function BandChip({ band, score }) {
  return (
    <span className={`whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${BAND_STYLES[band].chip}`}>
      {band} {score.toFixed(1)}
    </span>
  );
}

function SiteColumn({ site }) {
  return (
    <div className="rounded-lg border border-hairline bg-obsidian/60 p-3">
      <div className="min-h-[52px]">
        <div className="text-xs font-semibold text-ivory">{site.site_name}</div>
        <div className="text-[11px] text-muted">{site.country}</div>
      </div>
      <div className="mt-1.5">
        <BandChip band={site.overall_band} score={site.overall_score} />
      </div>
      <div className="mt-1.5 text-[11px] text-muted tabular-nums">
        {site.is_esds_native
          ? 'Already run by ESDS'
          : `Alone ${site.overall_without_wrapper.toFixed(1)} · with ESDS ${site.overall_with_wrapper.toFixed(1)}`}
      </div>
      {site.notes.map((n) => (
        <p key={n} className="mt-1 text-[11px] text-amber-800 dark:text-amber-200">{n}</p>
      ))}
      <div className="mt-3 space-y-2.5">
        {site.pillars.map((p) => (
          <div key={p.key}>
            <div className="flex items-baseline justify-between gap-2 text-[11px]">
              <span className="text-ivory">{p.label}</span>
              <span className="whitespace-nowrap text-muted tabular-nums">{p.band} {p.score.toFixed(0)}</span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-hairline" aria-hidden="true">
              <div className={`h-full rounded-full ${BAND_STYLES[p.band].bar}`} style={{ width: `${p.score}%` }} />
            </div>
          </div>
        ))}
      </div>
      <details className="mt-3 text-[11px]">
        <summary className="cursor-pointer font-medium text-champagne">Evidence and gaps</summary>
        <div className="mt-2 space-y-2.5">
          {site.pillars.map((p) => (
            <div key={p.key}>
              <div className="font-semibold text-ivory">{p.label} ({p.weight_pct}%)</div>
              {p.gaps.map((g) => (
                <div key={g} className="text-amber-800 dark:text-amber-200">To resolve: {g}</div>
              ))}
              {p.evidence.map((e) => (
                <div key={`${e.source}${e.text}`} className="break-words text-muted" title={`Source: ${e.source}`}>
                  {e.text}
                  {e.url && /^https?:\/\//i.test(e.url) && (
                    <>
                      {' '}
                      <a href={e.url} target="_blank" rel="noreferrer" className="underline hover:text-ivory">Source</a>
                    </>
                  )}
                </div>
              ))}
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}
