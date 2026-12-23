import React from 'react';
import { api } from '../api/client';
import PortalPage from './PortalPage';

const ERRORS = {
  cancelled: 'Sign-in was cancelled.',
  expired: 'That sign-in took too long or was already used. Please try again.',
  no_role: 'Your account has no SWARAJ DISHA role yet. Ask your ESDS administrator to add one.',
  disabled: 'Your access has been turned off. Contact ESDS.',
};

// There is no password field here on purpose: people sign in at ESDS's identity provider
export default function SignInPage({ ended }) {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('auth_error');
  const message = code
    ? ERRORS[code] || 'Sign-in is not working right now. Please try again, or contact ESDS.'
    : ended && 'Your session has ended. Sign in again to continue.';
  params.delete('auth_error');
  const query = params.toString();
  const returnTo = `${window.location.pathname}${query ? `?${query}` : ''}`;

  return (
    <PortalPage title="Sign in" subtitle="Global AI Factory Atlas · ESDS">
      <section className="space-y-4 rounded-2xl border border-hairline bg-panel p-8 text-center shadow-sm">
        {message && (
          <p role="alert" className="mx-auto max-w-md rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-500/10 dark:text-amber-200">
            {message}
          </p>
        )}
        <p className="text-sm text-muted">Use your work account. You will return here after signing in.</p>
        <a
          href={api.signInUrl(returnTo)}
          className="inline-block rounded-lg bg-ctaBg px-5 py-2.5 text-sm font-semibold text-ctaFg hover:bg-ctaHover"
        >
          Sign in
        </a>
      </section>
    </PortalPage>
  );
}
