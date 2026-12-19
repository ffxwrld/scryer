import { describe, expect, it } from 'vitest';
import {
  formatCurrencyAmount,
  formatPercent,
  formatPrice,
  formatSignedCurrency,
  formatTimestamp,
  formatVolume,
} from './formatters';

function normalizeSpaces(value: string): string {
  return value.replace(/[\u00a0\u202f]/g, ' ');
}

describe('formatters', () => {
  describe('formatPrice', () => {
    it('formats high-value decimal strings using en-US and pl-PL separators', () => {
      const en = normalizeSpaces(formatPrice('94210.50000000', 'en'));
      const enUs = normalizeSpaces(formatPrice('94210.50000000', 'en-US'));
      expect(en).toBe(enUs);
      expect(en).toBe('94,210.50');

      const pl = normalizeSpaces(formatPrice('94210.50000000', 'pl'));
      const plPl = normalizeSpaces(formatPrice('94210.50000000', 'pl-PL'));
      expect(pl).toBe(plPl);
      expect(pl).toBe('94 210,50');
    });

    it('preserves satoshi-level precision when explicit decimals are requested', () => {
      expect(formatPrice('0.00000001', 'en-US', 8)).toBe('0.00000001');
      expect(formatPrice('0.00000001', 'pl-PL', 8)).toBe('0,00000001');
    });
  });

  describe('formatVolume', () => {
    it('formats decimal volume strings across en and pl locales', () => {
      expect(normalizeSpaces(formatVolume('12345.67890000', 'en'))).toBe('12,345.68');
      expect(normalizeSpaces(formatVolume('12345.67890000', 'pl'))).toBe('12 345,68');
      expect(formatVolume('0.12340000', 'en-US')).toBe('0.1234');
      expect(formatVolume('0.12340000', 'pl-PL')).toBe('0,1234');
    });
  });

  describe('formatPercent', () => {
    it('uses explicit + and unicode minus (\u2212) prefixes for positive and negative values', () => {
      expect(formatPercent('2.34', 'en')).toBe('+2.34%');
      expect(formatPercent('2.34', 'pl')).toBe('+2,34%');
      expect(formatPercent('-1.25', 'en-US')).toBe('\u22121.25%');
      expect(formatPercent(-1.25, 'pl-PL')).toBe('\u22121,25%');
    });

    it('returns placeholder for empty/blank strings and avoids negative zero on small values', () => {
      expect(formatPercent('', 'en')).toBe('—');
      expect(formatPercent('   ', 'pl')).toBe('—');
      expect(formatPercent('-0.00', 'en')).toBe('+0.00%');
      expect(formatPercent('-0.001', 'en')).toBe('+0.00%');
      expect(formatPercent(-0.001, 'pl')).toBe('+0,00%');
    });

    it('preserves exact decimal precision on large decimal strings and formats negative zero/boundaries cleanly', () => {
      expect(formatPercent('99999999999999.99', 'en-US')).toBe('+99,999,999,999,999.99%');
      expect(normalizeSpaces(formatPercent('-1234.5678', 'pl-PL'))).toBe('\u22121 234,57%');
      expect(formatPercent('-0.004', 'en-US')).toBe('+0.00%');
      expect(formatPercent('NaN', 'en-US')).toBe('—');
      expect(formatCurrencyAmount('-0.004', 'PLN', 'en-US')).toBe('0.00 PLN');
      expect(formatSignedCurrency('-0.004', 'PLN', 'en-US')).toBe('+0.00 PLN');
      expect(formatCurrencyAmount('99999999999999.99', 'PLN', 'en-US')).toBe(
        '99,999,999,999,999.99 PLN',
      );
      expect(normalizeSpaces(formatCurrencyAmount('-1234.5678', 'PLN', 'pl-PL'))).toBe(
        '\u22121 234,57 PLN',
      );
      expect(formatCurrencyAmount('NaN', 'PLN', 'en-US')).toBe('—');
      expect(formatCurrencyAmount('', 'PLN', 'en-US')).toBe('—');
    });
  });

  describe('formatTimestamp', () => {
    it('formats UTC timestamps consistently for en/en-US and pl/pl-PL and supports LOCAL mode', () => {
      // 2026-12-13T19:30:45Z
      const unixSeconds = 1797190245;

      const enUtc = formatTimestamp(unixSeconds, 'en', 'UTC');
      expect(enUtc).toBe(formatTimestamp(unixSeconds, 'en-US', 'UTC'));
      expect(enUtc).toContain('19:30:45');

      const plUtc = formatTimestamp(unixSeconds, 'pl', 'UTC');
      expect(plUtc).toBe(formatTimestamp(unixSeconds, 'pl-PL', 'UTC'));
      expect(plUtc).toContain('19:30:45');

      const enLocal = formatTimestamp(unixSeconds, 'en-US', 'LOCAL');
      const plLocal = formatTimestamp(unixSeconds, 'pl-PL', 'LOCAL');
      expect(enLocal.length).toBeGreaterThan(0);
      expect(plLocal.length).toBeGreaterThan(0);
      expect(enLocal).toContain(':30:45');
      expect(plLocal).toContain(':30:45');
    });
  });
});
