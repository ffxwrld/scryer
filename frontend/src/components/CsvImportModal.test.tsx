import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import en from '../i18n/locales/en.json';
import pl from '../i18n/locales/pl.json';
import { MarketApiError } from '../lib/marketApi';
import * as riskApi from '../lib/riskApi';
import type { CsvImportResponse } from '../types/risk';
import { CsvImportModal } from './CsvImportModal';

const DRY_RUN_WITH_ERRORS: CsvImportResponse = {
  dry_run: true,
  broker: 'xtb',
  portfolio_id: null,
  portfolio_name: 'XTB Bad Rows',
  total_rows: 2,
  valid_rows: 1,
  error_rows: 1,
  detected_symbols: ['SPY'],
  new_instruments: [],
  warnings: ['WARN_FX_FALLBACK_LATEST'],
  errors: [
    {
      line_number: 3,
      field: 'symbol',
      error_code: 'ERR_CSV_FORMULA_INJECTION',
    },
  ],
  preview: [
    {
      line_number: 2,
      symbol: 'SPY',
      side: 'BUY',
      quantity: '2.00000000',
      price: '580.00000000',
      currency: 'USD',
      fx_rate_to_base: '4.04120000',
      fee: '0.00000000',
      executed_at: 1797190245,
    },
  ],
};

const DRY_RUN_VALID: CsvImportResponse = {
  dry_run: true,
  broker: 'ibkr',
  portfolio_id: null,
  portfolio_name: 'IBKR Core',
  total_rows: 2,
  valid_rows: 2,
  error_rows: 0,
  detected_symbols: ['NVDA', 'TSLA'],
  new_instruments: ['TSLA'],
  warnings: [],
  errors: [],
  preview: [
    {
      line_number: 2,
      symbol: 'NVDA',
      side: 'BUY',
      quantity: '10.00000000',
      price: '138.00000000',
      currency: 'USD',
      fx_rate_to_base: '4.05000000',
      fee: '1.05000000',
      executed_at: 1797190245,
    },
  ],
};

const COMMIT_SUCCESS: CsvImportResponse = {
  ...DRY_RUN_VALID,
  dry_run: false,
  portfolio_id: '22222222-2222-4222-8222-222222222222',
};

describe('CsvImportModal', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('rejects files larger than 2 MB on the client before calling the API', () => {
    const spyImport = vi.spyOn(riskApi, 'importPortfolioCsv');

    render(
      <I18nextProvider i18n={i18n}>
        <CsvImportModal open={true} timezoneMode="UTC" onClose={vi.fn()} onImported={vi.fn()} />
      </I18nextProvider>,
    );

    const oversizedFile = new File(['x'], 'oversized.csv', { type: 'text/csv' });
    Object.defineProperty(oversizedFile, 'size', { value: 2_097_153 });

    const fileInput = screen.getByTestId('csv-file-input') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [oversizedFile] } });

    expect(screen.getByTestId('csv-error-banner')).toHaveTextContent(
      en.errors.ERR_CSV_FILE_TOO_LARGE,
    );
    expect(spyImport).not.toHaveBeenCalled();
  });

  it('renders Step 1 dry_run preview, warnings, and line-numbered row errors while blocking save', async () => {
    const spyImport = vi.spyOn(riskApi, 'importPortfolioCsv').mockResolvedValue(DRY_RUN_WITH_ERRORS);

    render(
      <I18nextProvider i18n={i18n}>
        <CsvImportModal open={true} timezoneMode="UTC" onClose={vi.fn()} onImported={vi.fn()} />
      </I18nextProvider>,
    );

    fireEvent.change(screen.getByTestId('csv-portfolio-name-input'), {
      target: { value: 'XTB Bad Rows' },
    });
    const file = new File(['Symbol;Type\nSPY;Buy'], 'xtb.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByTestId('csv-file-input'), { target: { files: [file] } });

    fireEvent.click(screen.getByTestId('csv-validate-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('csv-preview-section')).toBeInTheDocument();
    });

    expect(spyImport).toHaveBeenCalledTimes(1);
    const formDataArg = spyImport.mock.calls[0]?.[0];
    expect(formDataArg?.get('dry_run')).toBe('true');
    expect(formDataArg?.get('broker')).toBe('xtb');

    expect(screen.getByTestId('csv-warnings-list')).toHaveTextContent(
      en.warnings.WARN_FX_FALLBACK_LATEST,
    );
    expect(screen.getByTestId('csv-errors-table')).toBeInTheDocument();
    expect(screen.getByTestId('csv-row-error-3')).toHaveTextContent('3');
    expect(screen.getByTestId('csv-row-error-3')).toHaveTextContent(
      en.errors.ERR_CSV_FORMULA_INJECTION,
    );
    expect(screen.getByTestId('csv-save-btn')).toBeDisabled();
  });

  it('completes Step 1 dry_run then Step 2 save, invokes onImported and closes modal', async () => {
    const spyImport = vi
      .spyOn(riskApi, 'importPortfolioCsv')
      .mockResolvedValueOnce(DRY_RUN_VALID)
      .mockResolvedValueOnce(COMMIT_SUCCESS);
    const onImported = vi.fn();
    const onClose = vi.fn();

    render(
      <I18nextProvider i18n={i18n}>
        <CsvImportModal open={true} timezoneMode="UTC" onClose={onClose} onImported={onImported} />
      </I18nextProvider>,
    );

    fireEvent.click(screen.getByTestId('csv-broker-ibkr'));
    fireEvent.change(screen.getByTestId('csv-portfolio-name-input'), {
      target: { value: 'IBKR Core' },
    });
    const file = new File(['Symbol,Buy/Sell\nNVDA,BUY'], 'ibkr.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByTestId('csv-file-input'), { target: { files: [file] } });

    // Step 1: dry_run=true
    fireEvent.click(screen.getByTestId('csv-validate-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('csv-preview-table')).toBeInTheDocument();
    });

    expect(screen.getByTestId('csv-new-instruments')).toHaveTextContent('TSLA');
    expect(screen.getByTestId('csv-save-btn')).toBeEnabled();

    // Step 2: dry_run=false
    fireEvent.click(screen.getByTestId('csv-save-btn'));

    await waitFor(() => {
      expect(onImported).toHaveBeenCalledWith('22222222-2222-4222-8222-222222222222');
    });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(spyImport).toHaveBeenCalledTimes(2);
    expect(spyImport.mock.calls[1]?.[0].get('dry_run')).toBe('false');
    expect(spyImport.mock.calls[1]?.[0].get('broker')).toBe('ibkr');
  });

  it('displays localized PL API error banner when validation endpoint returns error code', async () => {
    await act(async () => {
      await i18n.changeLanguage('pl');
    });
    vi.spyOn(riskApi, 'importPortfolioCsv').mockRejectedValue(
      new MarketApiError('ERR_CSV_FORMULA_INJECTION', {}, 422),
    );

    render(
      <I18nextProvider i18n={i18n}>
        <CsvImportModal open={true} timezoneMode="UTC" onClose={vi.fn()} onImported={vi.fn()} />
      </I18nextProvider>,
    );

    fireEvent.change(screen.getByTestId('csv-portfolio-name-input'), {
      target: { value: '=CMD()' },
    });
    const file = new File(['a,b\n1,2'], 'test.csv', { type: 'text/csv' });
    fireEvent.change(screen.getByTestId('csv-file-input'), { target: { files: [file] } });
    fireEvent.click(screen.getByTestId('csv-validate-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('csv-error-banner')).toHaveTextContent(
        pl.errors.ERR_CSV_FORMULA_INJECTION,
      );
    });
  });
});