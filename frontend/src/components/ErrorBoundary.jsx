import React, { Component } from 'react';

// Keeps one broken part from blanking the whole app. Change `key` to try again.
export default class ErrorBoundary extends Component {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error, info) {
    console.error(`${this.props.name} failed`, error, info?.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    if (this.props.silent) return null;
    return (
      <div role="alert" className="flex h-full min-h-[240px] w-full items-center justify-center bg-obsidian p-6 text-center">
        <div className="max-w-md space-y-3 rounded-2xl border border-hairline bg-panel p-6">
          <h2 className="font-display text-base font-semibold text-ivory">{this.props.name} could not be shown</h2>
          <p className="text-xs text-muted">Reload the page to try again. Saved briefs, RFQs and quotes are not affected.</p>
          <button
            onClick={() => window.location.reload()}
            className="rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover"
          >
            Reload page
          </button>
        </div>
      </div>
    );
  }
}
