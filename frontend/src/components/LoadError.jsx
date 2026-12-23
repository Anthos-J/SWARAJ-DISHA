import React from 'react';

export default function LoadError({ message, onRetry }) {
  return (
    <div role="alert" className="mx-auto max-w-md space-y-3 text-xs">
      <p className="text-ivory">{message}</p>
      <button
        type="button"
        onClick={onRetry}
        className="rounded-lg border border-hairline bg-panel px-3 py-1.5 font-medium text-ivory hover:border-champagne"
      >
        Try again
      </button>
    </div>
  );
}
