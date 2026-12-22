import React, { useState } from 'react';
import { FileUp, Lock, Sparkles, Upload, X } from 'lucide-react';
import { api } from '../api/client';
import { useAtlas } from '../state/AtlasContext';
import { EXECUTIVE_PRESETS } from '../utils/formatters';

const DEFAULT_FORM = {
  client_name: 'Confidential Enterprise Client',
  is_confidential: true,
  workload_type: 'pre_training',
  model_params_b: 70,
  concurrent_users: 25000,
  precision: 'bf16',
  requested_gpu: 'B300',
  requested_gpu_count: 64,
  ownership_mode: 'rent_cloud',
  target_region: 'India',
  residency_country: 'India',
  compliance_required: 'RBI, MeitY, India_Data_Residency',
  timeline_weeks: 13,
  contract_months: 36,
};

const MAX_PDF_BYTES = 10 * 1024 * 1024; // the server enforces the same limit

function parserLabel(parsed) {
  if (parsed.parser_mode !== 'llm') return 'built-in rules on this server (no external AI)';
  return `${parsed.parser_provider === 'gemini' ? 'Google Gemini' : 'Groq'} (external AI)`;
}

export default function BriefIntakeModal() {
  const {
    briefModalOpen,
    setBriefModalOpen,
    setActiveMatch,
    setMatchRailOpen,
    setActiveView,
    showToast,
  } = useAtlas();

  const [tab, setTab] = useState('text'); // 'text' | 'form'
  const [rawText, setRawText] = useState(EXECUTIVE_PRESETS[0].raw_text);
  const [isConfidential, setIsConfidential] = useState(true);
  const [pdfFile, setPdfFile] = useState(null);
  const [form, setForm] = useState(DEFAULT_FORM);
  const [parserBanner, setParserBanner] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  if (!briefModalOpen) return null;

  const runMatchWithSpec = async (specPayload, parser = null) => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.matchBrief(specPayload);
      setActiveMatch({ ...result, parser });
      setMatchRailOpen(true);
      setActiveView('map');
      setBriefModalOpen(false);
      showToast(
        `Matched ${result.total_candidates_evaluated} sites — top fit ${result.matches[0]?.fit_score ?? '—'}/100`,
        'success'
      );
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handlePreset = async (preset) => {
    setRawText(preset.raw_text);
    setIsConfidential(preset.is_confidential);
    setForm({
      ...preset.spec,
      requested_gpu_count: preset.spec.requested_gpu_count ?? '',
      residency_country: preset.spec.residency_country ?? '',
      compliance_required: (preset.spec.compliance_required || []).join(', '),
    });
    await runMatchWithSpec({ ...preset.spec, raw_input_text: preset.raw_text });
  };

  const handleParseOnly = async () => {
    setBusy(true);
    setError(null);
    setParserBanner(null);
    try {
      let parsed;
      if (pdfFile) {
        const fd = new FormData();
        fd.append('raw_text', rawText);
        fd.append('is_confidential', String(isConfidential));
        fd.append('file', pdfFile);
        parsed = await api.parseBriefForm(fd);
      } else {
        parsed = await api.parseBriefJson(rawText, isConfidential);
      }
      setForm({
        ...parsed.spec,
        requested_gpu_count: parsed.spec.requested_gpu_count ?? '',
        residency_country: parsed.spec.residency_country ?? '',
        compliance_required: (parsed.spec.compliance_required || []).join(', '),
      });
      setParserBanner(
        [`Read by ${parserLabel(parsed)}. Check the fields, then run the match.`, ...(parsed.warnings || [])].join(' ')
      );
      setTab('form');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const handleParseAndMatch = async () => {
    setBusy(true);
    setError(null);
    try {
      let parsed;
      if (pdfFile) {
        const fd = new FormData();
        fd.append('raw_text', rawText);
        fd.append('is_confidential', String(isConfidential));
        fd.append('file', pdfFile);
        parsed = await api.parseBriefForm(fd);
      } else {
        parsed = await api.parseBriefJson(rawText, isConfidential);
      }
      await runMatchWithSpec(
        { ...parsed.spec, raw_input_text: rawText || parsed.extracted_text_preview },
        parserLabel(parsed)
      );
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };

  const handleFormSubmit = async (e) => {
    e.preventDefault();
    const payload = {
      ...form,
      model_params_b: Number(form.model_params_b) || 70,
      concurrent_users: Number(form.concurrent_users) || 0,
      requested_gpu_count: form.requested_gpu_count ? Number(form.requested_gpu_count) : null,
      timeline_weeks: Number(form.timeline_weeks) || 13,
      contract_months: Number(form.contract_months) || 36,
      residency_country: form.residency_country || null,
      compliance_required: String(form.compliance_required || '')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
    };
    await runMatchWithSpec(payload);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/45 dark:bg-black/80 p-4 backdrop-blur-sm">
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-hairline bg-panel shadow-panel">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-hairline bg-elevated px-5 py-4">
          <div>
            <h2 className="font-display text-lg font-semibold text-ivory">
              Client Requirement Portal &amp; Match Engine
            </h2>
            <p className="text-xs text-muted">
              Translate RFP PDFs or target architectures into deterministic hardware BoMs, Fit Scores &amp; Split Plans.
            </p>
          </div>
          <button
            onClick={() => setBriefModalOpen(false)}
            className="rounded-lg border border-hairline p-1.5 text-muted hover:text-ivory"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="overflow-y-auto p-5 space-y-4">
          {/* 3 One-Click Executive Presets */}
          <div>
            <div className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-champagne">
              1-Click Executive Demo Presets
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              {EXECUTIVE_PRESETS.map((p) => (
                <button
                  key={p.id}
                  disabled={busy}
                  onClick={() => handlePreset(p)}
                  className="group rounded-xl border border-hairline bg-obsidian/90 p-3 text-left transition-all hover:border-champagne/60 hover:bg-elevated/80 disabled:opacity-50"
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="rounded border border-champagne/30 bg-champagne/10 px-1.5 py-0.5 font-mono text-[9px] text-champagne">
                      {p.badge}
                    </span>
                    <Sparkles className="h-3 w-3 text-champagne opacity-60 group-hover:opacity-100" />
                  </div>
                  <div className="mt-1.5 text-xs font-semibold text-ivory">{p.label}</div>
                  <div className="mt-1 line-clamp-2 text-[10px] leading-snug text-muted">
                    {p.raw_text}
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* Mode Tabs + Confidential Toggle */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline pb-3">
            <div className="flex gap-1 rounded-lg border border-hairline bg-obsidian p-0.5">
              <button
                onClick={() => setTab('text')}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                  tab === 'text' ? 'bg-elevated text-champagne' : 'text-muted hover:text-ivory'
                }`}
              >
                Upload RFP PDF / Plain English
              </button>
              <button
                onClick={() => setTab('form')}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                  tab === 'form' ? 'bg-elevated text-champagne' : 'text-muted hover:text-ivory'
                }`}
              >
                Structured Architecture Form
              </button>
            </div>

            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs text-amber-900 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
              <Lock className="h-3.5 w-3.5" />
              <span>Confidential Blind Mode</span>
              <input
                type="checkbox"
                checked={isConfidential}
                onChange={(e) => {
                  setIsConfidential(e.target.checked);
                  setForm((f) => ({ ...f, is_confidential: e.target.checked }));
                }}
                className="accent-champagne"
              />
            </label>
          </div>

          {parserBanner && (
            <div className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-900 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300">
              {parserBanner}
            </div>
          )}
          {error && (
            <div className="rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-800 dark:border-red-500/40 dark:bg-red-500/10 dark:text-red-300">
              {error}
            </div>
          )}

          {tab === 'text' ? (
            <div className="space-y-3">
              <textarea
                rows={4}
                value={rawText}
                onChange={(e) => setRawText(e.target.value)}
                placeholder="Paste client RFP summary or describe target model size, GPU ask, residency, and timeline..."
                className="w-full rounded-xl border border-hairline bg-obsidian p-3 text-xs text-ivory placeholder:text-muted/70 focus:border-champagne/60 focus:outline-none"
              />
              <label className="flex cursor-pointer items-center justify-between rounded-xl border border-dashed border-hairline bg-obsidian/70 px-4 py-3 text-xs text-muted hover:border-champagne/50">
                <span className="flex items-center gap-2">
                  <FileUp className="h-4 w-4 text-champagne" />
                  {pdfFile ? (
                    <span className="text-ivory font-medium">{pdfFile.name}</span>
                  ) : (
                    <span>Attach optional RFP PDF (up to 10 MB, 100 pages)</span>
                  )}
                </span>
                <span className="flex items-center gap-1 rounded border border-hairline bg-panel px-2 py-1 text-[11px] text-ivory">
                  <Upload className="h-3 w-3" /> Browse
                </span>
                <input
                  type="file"
                  accept="application/pdf,.pdf"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0] || null;
                    e.target.value = '';
                    if (file && file.size > MAX_PDF_BYTES) {
                      setPdfFile(null);
                      setError('PDF is larger than the 10 MB limit.');
                      return;
                    }
                    setError(null);
                    setPdfFile(file);
                  }}
                />
              </label>

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  disabled={busy}
                  onClick={handleParseOnly}
                  className="rounded-lg border border-hairline bg-obsidian px-4 py-2 text-xs font-medium text-ivory hover:border-champagne/50 disabled:opacity-50"
                >
                  Parse to Form
                </button>
                <button
                  disabled={busy}
                  onClick={handleParseAndMatch}
                  className="flex items-center gap-1.5 rounded-lg bg-ctaBg px-4 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50 shadow-glow transition-colors"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>{busy ? 'Compiling...' : 'Parse & Run Match Engine'}</span>
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleFormSubmit} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="Client Name">
                <input
                  className="atlas-input"
                  value={form.client_name}
                  onChange={(e) => setForm({ ...form, client_name: e.target.value })}
                />
              </Field>
              <Field label="Workload Type">
                <select
                  className="atlas-input"
                  value={form.workload_type}
                  onChange={(e) => setForm({ ...form, workload_type: e.target.value })}
                >
                  <option value="pre_training">Pre-Training</option>
                  <option value="fine_tuning">Fine-Tuning</option>
                  <option value="inference">Inference</option>
                  <option value="hybrid_train_infer">Hybrid Train + Infer</option>
                </select>
              </Field>
              <Field label="Model Size (B Params)">
                <input
                  type="number"
                  step="0.5"
                  className="atlas-input font-mono"
                  value={form.model_params_b}
                  onChange={(e) => setForm({ ...form, model_params_b: e.target.value })}
                />
              </Field>
              <Field label="Concurrent / Target Users">
                <input
                  type="number"
                  className="atlas-input font-mono"
                  value={form.concurrent_users}
                  onChange={(e) => setForm({ ...form, concurrent_users: e.target.value })}
                />
              </Field>
              <Field label="Requested GPU SKU">
                <select
                  className="atlas-input font-mono"
                  value={form.requested_gpu || ''}
                  onChange={(e) => setForm({ ...form, requested_gpu: e.target.value })}
                >
                  <option value="">Auto-Select</option>
                  {withCurrent(
                    ['B300', 'GB300', 'B200', 'GB200', 'H200', 'GH200', 'H100 SXM', 'MI355X', 'MI350X', 'MI325X', 'MI300X', 'A100 80GB', 'L40S'],
                    form.requested_gpu
                  ).map((g) => (
                    <option key={g} value={g}>
                      {g}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Explicit GPU Count (optional)">
                <input
                  type="number"
                  placeholder="Auto-size from VRAM"
                  className="atlas-input font-mono"
                  value={form.requested_gpu_count}
                  onChange={(e) => setForm({ ...form, requested_gpu_count: e.target.value })}
                />
              </Field>
              <Field label="Precision">
                <select
                  className="atlas-input font-mono"
                  value={form.precision}
                  onChange={(e) => setForm({ ...form, precision: e.target.value })}
                >
                  <option value="bf16">BF16 (2 B/param)</option>
                  <option value="fp16">FP16 (2 B/param)</option>
                  <option value="fp8">FP8 (1 B/param)</option>
                </select>
              </Field>
              <Field label="Ownership Mode">
                <select
                  className="atlas-input"
                  value={form.ownership_mode}
                  onChange={(e) => setForm({ ...form, ownership_mode: e.target.value })}
                >
                  <option value="rent_cloud">Rent Cloud (GPUaaS)</option>
                  <option value="build_own">Build / Own (OEM + Colo)</option>
                  <option value="either">Either (All Matchable)</option>
                </select>
              </Field>
              <Field label="Strict Residency Country / Bloc">
                <input
                  placeholder="e.g. India, EU, UAE (blank = Global)"
                  className="atlas-input"
                  value={form.residency_country}
                  onChange={(e) => setForm({ ...form, residency_country: e.target.value })}
                />
              </Field>
              <Field label="Compliance Tags (comma-separated)">
                <input
                  placeholder="RBI, MeitY, India_Data_Residency"
                  className="atlas-input font-mono"
                  value={form.compliance_required}
                  onChange={(e) => setForm({ ...form, compliance_required: e.target.value })}
                />
              </Field>
              <Field label="Timeline Deadline (Weeks)">
                <input
                  type="number"
                  className="atlas-input font-mono"
                  value={form.timeline_weeks}
                  onChange={(e) => setForm({ ...form, timeline_weeks: e.target.value })}
                />
              </Field>
              <Field label="Contract Term (Months)">
                <input
                  type="number"
                  className="atlas-input font-mono"
                  value={form.contract_months}
                  onChange={(e) => setForm({ ...form, contract_months: e.target.value })}
                />
              </Field>

              <div className="sm:col-span-2 flex justify-end gap-2 pt-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="flex items-center gap-1.5 rounded-lg bg-ctaBg px-5 py-2 text-xs font-semibold text-ctaFg hover:bg-ctaHover disabled:opacity-50 shadow-glow transition-colors"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>{busy ? 'Running Engine...' : 'Compile BoM & Match Facilities'}</span>
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}

// A parsed GPU outside the list must stay selected, not silently show another one
function withCurrent(options, current) {
  return !current || options.includes(current) ? options : [current, ...options];
}

function Field({ label, children }) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-medium text-muted">{label}</span>
      {children}
    </label>
  );
}
