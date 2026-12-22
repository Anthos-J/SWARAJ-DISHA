import React, { useState } from 'react';
import { BookOpen, ExternalLink, X } from 'lucide-react';
import { useAtlas } from '../state/AtlasContext';

export default function AttributionFooter() {
  const { attribution } = useAtlas();
  const [modalOpen, setModalOpen] = useState(false);

  const footerText =
    attribution?.short_footer ||
    'Data: Epoch AI (CC BY 4.0) · American Compute · EuroHPC JU · ESDS';

  return (
    <>
      <footer className="relative z-30 flex h-8 shrink-0 items-center justify-between border-t border-hairline bg-panel px-4 text-[11px] text-muted">
        <div className="flex items-center gap-2 truncate">
          <span className="h-1.5 w-1.5 rounded-full bg-champagne/80" />
          <span className="truncate">{footerText}</span>
        </div>
        <button
          onClick={() => setModalOpen(true)}
          className="flex shrink-0 items-center gap-1 font-medium text-champagne hover:underline"
        >
          <BookOpen className="h-3 w-3" />
          <span>Sources &amp; Provenance</span>
        </button>
      </footer>

      {modalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/45 dark:bg-black/75 p-4 backdrop-blur-sm">
          <div className="w-full max-w-2xl rounded-2xl border border-hairline bg-panel shadow-panel overflow-hidden">
            <div className="flex items-center justify-between border-b border-hairline bg-elevated px-5 py-3.5">
              <div>
                <h2 className="font-display text-base font-semibold text-ivory">
                  Sources, Licensing &amp; Data Provenance
                </h2>
                <p className="text-xs text-muted">
                  Read-only master dataset: <code className="font-mono text-champagne">data/processed/atlas.db</code>
                </p>
              </div>
              <button
                onClick={() => setModalOpen(false)}
                className="rounded-lg border border-hairline p-1.5 text-muted hover:text-ivory"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="max-h-[70vh] overflow-y-auto p-5 space-y-3">
              {(attribution?.sources || []).map((src) => (
                <div
                  key={src.source_name}
                  className="rounded-xl border border-hairline bg-obsidian/70 p-3.5"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-ivory">{src.source_name}</div>
                      <div className="mt-0.5 text-xs text-muted">{src.citation}</div>
                    </div>
                    <span className="shrink-0 rounded border border-champagne/30 bg-champagne/10 px-2 py-0.5 font-mono text-[10px] text-champagne">
                      {src.license}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted">
                    <span className="font-mono">Updated: {src.updated}</span>
                    {src.url && (
                      <a
                        href={src.url}
                        target="_blank"
                        rel="noreferrer"
                        className="flex items-center gap-1 text-champagne hover:underline"
                      >
                        <span>Visit Source</span>
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                </div>
              ))}
              {!attribution?.sources?.length && (
                <div className="text-center text-xs text-muted py-6">
                  Attribution metadata loading from /api/attribution...
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
