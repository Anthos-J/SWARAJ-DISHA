import React, { Suspense, lazy, useEffect } from 'react';
import ErrorBoundary from './components/ErrorBoundary';

// Loaded separately, so suppliers and partners never download the map or charts
const AtlasApp = lazy(() => import('./AtlasShell'));
const VendorQuotePage = lazy(() => import('./components/VendorQuotePage'));
const PartnerClaimPage = lazy(() => import('./components/PartnerClaimPage'));

function pageFor(pathname) {
  const vendorMatch = pathname.match(/^\/vendor-quote\/([^/]+)\/?$/);
  if (vendorMatch) {
    let token = vendorMatch[1];
    try {
      token = decodeURIComponent(token);
    } catch {
      // A damaged link goes to the server as it is, which answers "invalid link"
    }
    return <VendorQuotePage token={token} />;
  }
  if (/^\/partner-claim\/?$/.test(pathname)) return <PartnerClaimPage />;
  return <AtlasApp />;
}

export default function App() {
  // Apply saved theme immediately even on standalone /vendor-quote/:token and /partner-claim
  useEffect(() => {
    try {
      const saved = localStorage.getItem('esds_atlas_theme_v1');
      document.documentElement.classList.toggle('dark', saved === 'dark');
    } catch {
      // ignore
    }
  }, []);

  return (
    <ErrorBoundary name="This page">
      <Suspense
        fallback={
          <div role="status" className="flex min-h-screen items-center justify-center bg-obsidian text-sm text-muted">
            Loading SWARAJ DISHA...
          </div>
        }
      >
        {pageFor(window.location.pathname)}
      </Suspense>
    </ErrorBoundary>
  );
}
