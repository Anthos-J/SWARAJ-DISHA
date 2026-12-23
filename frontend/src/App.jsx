import React, { Suspense, lazy, useEffect } from 'react';
import ErrorBoundary from './components/ErrorBoundary';
import { RequireSignIn } from './state/AuthContext';

// Loaded separately, so suppliers and partners never download the map or charts
const HomePage = lazy(() => import('./components/HomePage'));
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
  // Suppliers use their private link, so only the pages below need an account
  return (
    <RequireSignIn>
      {/^\/partner-claim\/?$/.test(pathname) ? <PartnerClaimPage /> : <HomePage />}
    </RequireSignIn>
  );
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
