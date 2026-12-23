import React, { useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { api } from '../api/client';
import Dialog from './Dialog';

// The server checks the file first. Prices change only after the person confirms.
export default function RateCardUpload({ onReplaced }) {
  const inputRef = useRef(null);
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const send = async (chosen, confirm) => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.uploadRateCard(chosen, confirm);
      if (res.applied) {
        close();
        onReplaced(res);
      } else {
        setResult(res);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const choose = (e) => {
    const chosen = e.target.files?.[0];
    e.target.value = ''; // so the same file can be chosen again after a fix
    if (!chosen) return;
    setFile(chosen);
    setResult(null);
    send(chosen, false);
  };

  const close = () => {
    setFile(null);
    setResult(null);
    setError(null);
  };

  const problems = result?.problems || [];
  const ready = result && problems.length === 0;

  return (
    <>
      <input ref={inputRef} type="file" accept=".xlsx" onChange={choose} className="hidden" aria-label="Rate card Excel file" />
      <button
        type="button"
        onClick={() => inputRef.current.click()}
        className="flex items-center gap-1.5 rounded-lg bg-ctaBg px-3 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover"
      >
        <Upload className="h-3.5 w-3.5" /> Upload filled-in Excel
      </button>
      {file && (
        <Dialog labelledBy="rate-upload-title" onClose={close} className="max-w-lg">
          <div className="space-y-3 p-5 text-xs">
            <h2 id="rate-upload-title" className="font-display text-base font-semibold text-ivory">
              {ready ? 'Replace the rate card?' : problems.length || error ? 'This file needs fixing' : 'Checking the file...'}
            </h2>
            <p className="break-all text-muted">{file.name}</p>
            {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
            {problems.length > 0 && (
              <ul role="alert" className="max-h-64 list-disc space-y-1 overflow-y-auto pl-4 text-ivory">
                {problems.map((p) => <li key={p}>{p}</li>)}
              </ul>
            )}
            {ready && (
              <div className="space-y-2 text-ivory">
                <p>
                  <strong>{result.name}</strong>: {result.gpu_count} GPUs and {result.service_count} services, marked{' '}
                  <strong>{result.is_sample ? 'SAMPLE' : 'REAL'}</strong>.
                </p>
                <p>New comparisons and files will use these prices straight away.</p>
              </div>
            )}
            <div className="flex justify-end gap-2 pt-1">
              <button type="button" onClick={close} className="rounded-lg border border-hairline px-3 py-2 font-medium text-muted hover:text-ivory">
                {ready ? 'Cancel' : 'Close'}
              </button>
              {ready && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => send(file, true)}
                  className="rounded-lg bg-ctaBg px-3 py-2 font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50"
                >
                  {busy ? 'Replacing...' : 'Replace prices'}
                </button>
              )}
            </div>
          </div>
        </Dialog>
      )}
    </>
  );
}
