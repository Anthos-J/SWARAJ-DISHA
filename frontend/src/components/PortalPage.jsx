import React from 'react';
import { LogOut, Zap } from 'lucide-react';
import PublicFooter from './PublicFooter';

// The frame for pages outside the main app: sign-in, partner home and client files
export default function PortalPage({ title, subtitle, auth, children }) {
  return (
    <div className="min-h-screen bg-obsidian px-4 py-8 text-ivory">
      <div className="mx-auto max-w-3xl space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-champagne/40 bg-champagne/10">
              <Zap className="h-5 w-5 text-champagne" />
            </div>
            <div>
              <h1 className="font-display text-xl font-semibold text-ivory">SWARAJ DISHA — {title}</h1>
              {subtitle && <p className="text-xs text-muted">{subtitle}</p>}
            </div>
          </div>
          {auth && !auth.isDemo && (
            <button
              type="button"
              onClick={auth.signOut}
              className="inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-panel px-3 py-1.5 text-xs text-ivory hover:border-champagne"
            >
              <LogOut className="h-3.5 w-3.5" /> Sign out {auth.user.name}
            </button>
          )}
        </header>
        <main className="space-y-5">{children}</main>
        <PublicFooter />
      </div>
    </div>
  );
}
