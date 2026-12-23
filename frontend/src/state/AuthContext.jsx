import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, SIGNED_OUT_EVENT } from '../api/client';
import LoadError from '../components/LoadError';
import SignInPage from '../components/SignInPage';

const AuthContext = createContext(null);

// Shows its children only to a signed-in user. The server checks every request as well, so this
// decides what to display, never what is allowed.
export function RequireSignIn({ children }) {
  const [me, setMe] = useState(null); // { mode, user }
  const [error, setError] = useState(null);
  const [ended, setEnded] = useState(false);

  const load = useCallback(() => {
    setError(null);
    api.whoAmI().then(setMe).catch((err) => setError(err.message));
  }, []);

  useEffect(() => {
    load();
    const onSignedOut = () => {
      setEnded(true);
      setMe((prev) => (prev ? { ...prev, user: null } : prev));
    };
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
  }, [load]);

  const signOut = useCallback(async () => {
    await api.signOut();
    window.location.assign('/');
  }, []);

  const value = useMemo(() => {
    const roles = me?.user?.roles || [];
    return {
      user: me?.user || null,
      isDemo: me?.mode === 'demo',
      isStaff: roles.includes('presales') || roles.includes('ops_admin'),
      isOps: roles.includes('ops_admin'),
      isPartner: roles.includes('partner'),
      signOut,
    };
  }, [me, signOut]);

  if (error) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-obsidian p-6 text-center">
        <LoadError message={error} onRetry={load} />
      </div>
    );
  }
  if (!me) {
    return (
      <div role="status" className="flex min-h-screen items-center justify-center bg-obsidian text-sm text-muted">
        Loading SWARAJ DISHA...
      </div>
    );
  }
  if (!me.user) return <SignInPage ended={ended} />;
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside RequireSignIn');
  return ctx;
}
