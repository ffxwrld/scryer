import { AlertTriangle, CheckCircle2, FileWarning, Upload, X } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ApiErrorState } from '../hooks/usePortfolioSummary';
import {
  formatPrice,
  formatQuantity,
  formatTimestamp,
  normalizeLocale,
} from '../lib/formatters';
import { MarketApiError } from '../lib/marketApi';
import { importPortfolioCsv } from '../lib/riskApi';
import type { TimezoneMode } from '../types/market';
import type { CsvBroker, CsvImportResponse } from '../types/risk';

export interface CsvImportModalProps {
  open: boolean;
  timezoneMode: TimezoneMode;
  onClose: () => void;
  onImported: (portfolioId: string) => void;
}

const MAX_CSV_BYTES = 2_097_152; // 2 MB

function formatFileSize(bytes: number, locale: 'en-US' | 'pl-PL'): string {
  const fmt = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
  if (bytes >= 1024 * 1024) {
    return `${fmt.format(bytes / (1024 * 1024))} MB`;
  }
  if (bytes >= 1024) {
    return `${fmt.format(bytes / 1024)} KB`;
  }
  return `${fmt.format(bytes)} B`;
}

function formatErrorText(
  error: ApiErrorState,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const status =
    typeof error.meta.status === 'number' || typeof error.meta.status === 'string'
      ? String(error.meta.status)
      : '';
  return t(`errors.${error.code}`, {
    status,
    defaultValue: t('errors.ERR_UNKNOWN'),
  });
}

export function CsvImportModal({
  open,
  timezoneMode,
  onClose,
  onImported,
}: CsvImportModalProps) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const bcp47 = normalizeLocale(lang);
  const intFmt = new Intl.NumberFormat(bcp47);
  const titleId = useId();

  const [broker, setBroker] = useState<CsvBroker>('xtb');
  const [portfolioName, setPortfolioName] = useState<string>('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [clientError, setClientError] = useState<string | null>(null);
  const [apiError, setApiError] = useState<ApiErrorState | null>(null);
  const [dryRunResult, setDryRunResult] = useState<CsvImportResponse | null>(null);
  const [submittingMode, setSubmittingMode] = useState<'dry_run' | 'save' | null>(null);

  const controllerRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) {
      controllerRef.current?.abort();
      setClientError(null);
      setApiError(null);
      setDryRunResult(null);
      setSubmittingMode(null);
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && submittingMode === null) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [open, onClose, submittingMode]);

  useEffect(() => {
    return () => {
      controllerRef.current?.abort();
    };
  }, []);

  if (!open) {
    return null;
  }

  const handleFileChange = (file: File | null) => {
    setDryRunResult(null);
    setApiError(null);

    if (!file) {
      setSelectedFile(null);
      setClientError(null);
      return;
    }

    if (file.size > MAX_CSV_BYTES) {
      setSelectedFile(null);
      setClientError(t('errors.ERR_CSV_FILE_TOO_LARGE'));
      return;
    }

    setSelectedFile(file);
    setClientError(null);
  };

  const runImport = async (dryRun: boolean) => {
    const trimmedName = portfolioName.trim();
    if (!trimmedName || !selectedFile) {
      setClientError(t('risk.csv.missingFieldsError'));
      return;
    }
    if (selectedFile.size > MAX_CSV_BYTES) {
      setClientError(t('errors.ERR_CSV_FILE_TOO_LARGE'));
      return;
    }

    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;

    setClientError(null);
    setApiError(null);
    setSubmittingMode(dryRun ? 'dry_run' : 'save');

    const formData = new FormData();
    formData.append('file', selectedFile);
    formData.append('broker', broker);
    formData.append('portfolio_name', trimmedName);
    formData.append('dry_run', dryRun ? 'true' : 'false');

    try {
      const res = await importPortfolioCsv(formData, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setSubmittingMode(null);

      if (dryRun) {
        setDryRunResult(res);
      } else if (res.portfolio_id) {
        onImported(res.portfolio_id);
        onClose();
      } else {
        setDryRunResult(res);
      }
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      if (controller.signal.aborted) {
        return;
      }
      setSubmittingMode(null);
      if (err instanceof MarketApiError) {
        setApiError({ code: err.errorCode, meta: err.meta });
      } else {
        setApiError({ code: 'ERR_UNKNOWN', meta: {} });
      }
    }
  };

  const canSave =
    submittingMode === null &&
    dryRunResult !== null &&
    dryRunResult.dry_run &&
    dryRunResult.valid_rows > 0 &&
    dryRunResult.error_rows === 0;

  const displayedError = clientError ?? (apiError ? formatErrorText(apiError, t) : null);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/75 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && submittingMode === null) {
          onClose();
        }
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid="csv-import-modal"
        className="flex max-h-[90dvh] w-full max-w-4xl flex-col overflow-hidden rounded-sm border border-border-strong bg-surface text-text-primary"
      >
        {/* Modal Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-border bg-surface-elevated px-4 py-2.5">
          <h2 id={titleId} className="text-[13px] font-semibold text-text-primary">
            {t('risk.csv.modalTitle')}
          </h2>
          <button
            type="button"
            data-testid="csv-modal-close-btn"
            aria-label={t('risk.csv.closeAria')}
            disabled={submittingMode !== null}
            onClick={onClose}
            className="btn-terminal hover-surface inline-flex h-6 w-6 items-center justify-center rounded-xs border border-border bg-canvas text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            <X size={14} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>

        {/* Scrollable Modal Body */}
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
          {/* Form Fields */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <span className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                {t('risk.csv.brokerLabel')}
              </span>
              <div className="mt-1 grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  data-testid="csv-broker-xtb"
                  aria-pressed={broker === 'xtb'}
                  onClick={() => {
                    setBroker('xtb');
                    setDryRunResult(null);
                  }}
                  className={`btn-terminal h-8 rounded-xs border px-2 text-xs font-medium ${
                    broker === 'xtb'
                      ? 'border-accent bg-surface-selected text-text-primary'
                      : 'hover-surface border-border bg-canvas text-text-secondary'
                  }`}
                >
                  {t('risk.csv.brokerXtb')}
                </button>
                <button
                  type="button"
                  data-testid="csv-broker-ibkr"
                  aria-pressed={broker === 'ibkr'}
                  onClick={() => {
                    setBroker('ibkr');
                    setDryRunResult(null);
                  }}
                  className={`btn-terminal h-8 rounded-xs border px-2 text-xs font-medium ${
                    broker === 'ibkr'
                      ? 'border-accent bg-surface-selected text-text-primary'
                      : 'hover-surface border-border bg-canvas text-text-secondary'
                  }`}
                >
                  {t('risk.csv.brokerIbkr')}
                </button>
              </div>
            </div>

            <div>
              <label
                htmlFor="csv-portfolio-name"
                className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
              >
                {t('risk.csv.portfolioNameLabel')}
              </label>
              <input
                id="csv-portfolio-name"
                data-testid="csv-portfolio-name-input"
                type="text"
                maxLength={80}
                value={portfolioName}
                onChange={(e) => {
                  setPortfolioName(e.target.value);
                  setDryRunResult(null);
                }}
                placeholder={t('risk.csv.portfolioNamePlaceholder')}
                className="mt-1 h-8 w-full rounded-xs border border-border-strong bg-canvas px-2.5 text-xs text-text-primary placeholder:text-text-muted focus-visible:outline-2 focus-visible:outline-accent"
              />
            </div>
          </div>

          {/* File Picker */}
          <div>
            <label
              htmlFor="csv-file-input"
              className="block text-[11px] font-medium uppercase tracking-[0.06em] text-text-secondary"
            >
              {t('risk.csv.fileLabel')}
            </label>
            <div className="mt-1 flex flex-wrap items-center justify-between gap-2 rounded-xs border border-dashed border-border-strong bg-canvas/70 px-3 py-2.5">
              <div className="flex min-w-0 items-center gap-2 text-xs">
                <Upload size={15} strokeWidth={1.75} className="shrink-0 text-accent" aria-hidden="true" />
                <span className="truncate text-text-secondary">
                  {selectedFile
                    ? t('risk.csv.fileSelected', {
                        name: selectedFile.name,
                        size: formatFileSize(selectedFile.size, bcp47),
                      })
                    : t('risk.csv.fileDropHint')}
                </span>
              </div>
              <input
                ref={fileInputRef}
                id="csv-file-input"
                data-testid="csv-file-input"
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
                className="text-xs text-text-secondary file:mr-2 file:cursor-pointer file:rounded-xs file:border file:border-border file:bg-surface-elevated file:px-2.5 file:py-1 file:text-xs file:font-medium file:text-text-primary hover:file:bg-surface-hover"
              />
            </div>
          </div>

          {/* Error Banner */}
          {displayedError && (
            <div
              role="alert"
              data-testid="csv-error-banner"
              className="flex items-center gap-2 rounded-xs border border-down/40 bg-down-tint px-3 py-2 text-xs text-down"
            >
              <FileWarning size={15} strokeWidth={1.75} className="shrink-0" aria-hidden="true" />
              <span>{displayedError}</span>
            </div>
          )}

          {/* Dry Run Summary & Tables */}
          {dryRunResult && (
            <div data-testid="csv-preview-section" className="space-y-3 border-t border-border pt-3">
              {/* Summary Strip */}
              <div
                data-testid="csv-preview-summary"
                className="grid grid-cols-2 divide-x divide-y divide-border rounded-xs border border-border bg-canvas/50 sm:grid-cols-5 sm:divide-y-0"
              >
                <div className="px-2.5 py-1.5">
                  <div className="text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    {t('risk.csv.summary.totalRows')}
                  </div>
                  <div data-testid="csv-total-rows" className="num-mono text-sm font-semibold text-text-primary">
                    {intFmt.format(dryRunResult.total_rows)}
                  </div>
                </div>
                <div className="px-2.5 py-1.5">
                  <div className="text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    {t('risk.csv.summary.validRows')}
                  </div>
                  <div data-testid="csv-valid-rows" className="num-mono text-sm font-semibold text-up">
                    {intFmt.format(dryRunResult.valid_rows)}
                  </div>
                </div>
                <div className="px-2.5 py-1.5">
                  <div className="text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    {t('risk.csv.summary.errorRows')}
                  </div>
                  <div
                    data-testid="csv-error-rows"
                    className={`num-mono text-sm font-semibold ${
                      dryRunResult.error_rows > 0 ? 'text-down' : 'text-text-secondary'
                    }`}
                  >
                    {intFmt.format(dryRunResult.error_rows)}
                  </div>
                </div>
                <div className="px-2.5 py-1.5">
                  <div className="text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    {t('risk.csv.summary.detectedSymbols')}
                  </div>
                  <div className="num-mono truncate text-xs font-medium text-text-primary">
                    {dryRunResult.detected_symbols.length > 0
                      ? dryRunResult.detected_symbols.join(', ')
                      : '—'}
                  </div>
                </div>
                <div className="px-2.5 py-1.5">
                  <div className="text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                    {t('risk.csv.summary.newInstruments')}
                  </div>
                  <div
                    data-testid="csv-new-instruments"
                    className="num-mono truncate text-xs font-medium text-accent"
                  >
                    {dryRunResult.new_instruments.length > 0
                      ? dryRunResult.new_instruments.join(', ')
                      : '—'}
                  </div>
                </div>
              </div>

              {/* Warnings */}
              {dryRunResult.warnings.length > 0 && (
                <div
                  data-testid="csv-warnings-list"
                  className="space-y-1 rounded-xs border border-stale/50 bg-stale-tint px-3 py-2 text-xs text-stale"
                >
                  <div className="flex items-center gap-1.5 font-semibold">
                    <AlertTriangle size={14} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('risk.csv.warningsTitle')}</span>
                  </div>
                  <ul className="list-inside list-disc space-y-0.5 text-text-primary">
                    {dryRunResult.warnings.map((warnCode, idx) => (
                      <li key={`${warnCode}-${idx}`}>
                        {t(`warnings.${warnCode}`, { defaultValue: warnCode })}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Row Validation Errors */}
              {dryRunResult.errors.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between">
                    <h4 className="text-xs font-semibold text-down">
                      {t('risk.csv.errorsTitle')}
                    </h4>
                    <span className="text-[11px] text-text-secondary">
                      {t('risk.csv.fixErrorsHint')}
                    </span>
                  </div>
                  <div className="max-h-40 overflow-auto rounded-xs border border-down/40">
                    <table data-testid="csv-errors-table" className="w-full border-collapse text-xs">
                      <thead className="sticky top-0 bg-surface-elevated">
                        <tr className="h-7 border-b border-border text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                          <th className="px-2.5 text-right">{t('risk.csv.errColumns.line')}</th>
                          <th className="px-2.5 text-left">{t('risk.csv.errColumns.field')}</th>
                          <th className="px-2.5 text-left">{t('risk.csv.errColumns.reason')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dryRunResult.errors.map((err, idx) => (
                          <tr
                            key={`${err.line_number}-${err.field}-${idx}`}
                            data-testid={`csv-row-error-${err.line_number}`}
                            className="h-7 border-b border-border bg-down-tint/40 last:border-b-0"
                          >
                            <td className="num-mono px-2.5 text-right font-semibold text-down">
                              {err.line_number}
                            </td>
                            <td className="num-mono px-2.5 text-left text-text-primary">
                              {err.field}
                            </td>
                            <td className="px-2.5 text-left text-down">
                              {t(`errors.${err.error_code}`, { defaultValue: err.error_code })}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Valid Preview Rows */}
              {dryRunResult.preview.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-xs font-semibold text-text-primary">
                    <CheckCircle2 size={14} strokeWidth={1.75} className="text-up" aria-hidden="true" />
                    <span>
                      {t('risk.csv.previewTitle', {
                        value: intFmt.format(dryRunResult.preview.length),
                      })}
                    </span>
                  </div>
                  <div className="max-h-56 overflow-auto rounded-xs border border-border">
                    <table
                      data-testid="csv-preview-table"
                      className="w-full min-w-[680px] border-collapse text-xs"
                    >
                      <thead className="sticky top-0 bg-surface-elevated">
                        <tr className="h-7 border-b border-border text-[10px] font-medium uppercase tracking-[0.06em] text-text-secondary">
                          <th className="px-2 text-right">{t('risk.csv.previewColumns.line')}</th>
                          <th className="px-2 text-left">{t('risk.csv.previewColumns.symbol')}</th>
                          <th className="px-2 text-left">{t('risk.csv.previewColumns.side')}</th>
                          <th className="px-2 text-right">{t('risk.csv.previewColumns.quantity')}</th>
                          <th className="px-2 text-right">{t('risk.csv.previewColumns.price')}</th>
                          <th className="px-2 text-right">{t('risk.csv.previewColumns.fxRate')}</th>
                          <th className="px-2 text-right">{t('risk.csv.previewColumns.fee')}</th>
                          <th className="px-2 text-right">
                            {t('risk.csv.previewColumns.executedAt')}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {dryRunResult.preview.map((row) => (
                          <tr
                            key={`${row.line_number}-${row.symbol}`}
                            className="hover-surface h-7 border-b border-border last:border-b-0"
                          >
                            <td className="num-mono px-2 text-right text-text-muted">
                              {row.line_number}
                            </td>
                            <td className="num-mono px-2 text-left font-semibold text-text-primary">
                              {row.symbol}
                            </td>
                            <td
                              className={`num-mono px-2 text-left font-semibold ${
                                row.side === 'BUY' ? 'text-up' : 'text-down'
                              }`}
                            >
                              {row.side}
                            </td>
                            <td className="num-mono px-2 text-right text-text-primary">
                              {formatQuantity(row.quantity, lang)}
                            </td>
                            <td className="num-mono px-2 text-right text-text-primary">
                              {formatPrice(row.price, lang)}{' '}
                              <span className="text-[10px] text-text-muted">{row.currency}</span>
                            </td>
                            <td className="num-mono px-2 text-right text-fx">
                              {formatPrice(row.fx_rate_to_base, lang, 4)}
                            </td>
                            <td className="num-mono px-2 text-right text-text-secondary">
                              {formatPrice(row.fee, lang, 2)}
                            </td>
                            <td className="num-mono px-2 text-right text-text-secondary">
                              {formatTimestamp(row.executed_at, lang, timezoneMode)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-border bg-surface-elevated px-4 py-2.5">
          <button
            type="button"
            data-testid="csv-cancel-btn"
            disabled={submittingMode !== null}
            onClick={onClose}
            className="btn-terminal hover-surface h-8 rounded-sm border border-border bg-surface px-3 text-xs font-medium text-text-secondary hover:text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            {t('risk.csv.cancelBtn')}
          </button>

          <button
            type="button"
            data-testid="csv-validate-btn"
            disabled={submittingMode !== null}
            onClick={() => void runImport(true)}
            className="btn-terminal hover-surface h-8 rounded-sm border border-border-strong bg-surface px-3 text-xs font-semibold text-text-primary disabled:cursor-not-allowed disabled:text-text-disabled"
          >
            {submittingMode === 'dry_run' ? t('risk.csv.validating') : t('risk.csv.validateBtn')}
          </button>

          <button
            type="button"
            data-testid="csv-save-btn"
            disabled={!canSave}
            onClick={() => void runImport(false)}
            className="btn-terminal h-8 rounded-sm border border-accent bg-accent-tint px-3.5 text-xs font-semibold text-text-primary hover:bg-accent/25 disabled:cursor-not-allowed disabled:border-border disabled:bg-surface disabled:text-text-disabled"
          >
            {submittingMode === 'save' ? t('risk.csv.saving') : t('risk.csv.saveBtn')}
          </button>
        </div>
      </div>
    </div>
  );
}
