import { describe, expect, it } from 'vitest';
import en from './locales/en.json';
import pl from './locales/pl.json';

type JsonValue = string | number | boolean | null | JsonObject | JsonValue[];
interface JsonObject {
  [key: string]: JsonValue;
}

function flattenEntries(obj: JsonObject, prefix = ''): Map<string, unknown> {
  const entries = new Map<string, unknown>();
  for (const [key, value] of Object.entries(obj)) {
    const fullKey = prefix ? `${prefix}.${key}` : key;
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
      for (const [nestedKey, nestedValue] of flattenEntries(value, fullKey)) {
        entries.set(nestedKey, nestedValue);
      }
    } else {
      entries.set(fullKey, value);
    }
  }
  return entries;
}

describe('i18n locale dictionaries', () => {
  it('en.json and pl.json have 100% key parity and non-empty string values', () => {
    const enEntries = flattenEntries(en as JsonObject);
    const plEntries = flattenEntries(pl as JsonObject);

    const enKeys = [...enEntries.keys()].sort();
    const plKeys = [...plEntries.keys()].sort();

    const missingInPl = enKeys.filter((key) => !plEntries.has(key));
    const extraInPl = plKeys.filter((key) => !enEntries.has(key));

    expect(missingInPl).toEqual([]);
    expect(extraInPl).toEqual([]);
    expect(enKeys.length).toBeGreaterThan(0);

    for (const key of enKeys) {
      const enVal = enEntries.get(key);
      const plVal = plEntries.get(key);
      expect(typeof enVal, `en.${key} must be a string`).toBe('string');
      expect(typeof plVal, `pl.${key} must be a string`).toBe('string');
      expect(String(enVal).trim().length, `en.${key} must be non-empty`).toBeGreaterThan(0);
      expect(String(plVal).trim().length, `pl.${key} must be non-empty`).toBeGreaterThan(0);
    }
  });

  it('includes all required backend error_code translations', () => {
    const requiredErrorCodes = [
      'ERR_INSTRUMENT_NOT_FOUND',
      'ERR_INVALID_INTERVAL',
      'ERR_VALIDATION_FAILED',
      'ERR_HTTP_ERROR',
      'ERR_INTERNAL_SERVER_ERROR',
      'ERR_PORTFOLIO_NOT_FOUND',
      'ERR_FX_RATE_UNAVAILABLE',
      'ERR_MARKET_DATA_UNAVAILABLE',
      'ERR_NETWORK',
      'ERR_UNKNOWN',
    ] as const;

    for (const code of requiredErrorCodes) {
      expect(en.errors[code].trim().length).toBeGreaterThan(0);
      expect(pl.errors[code].trim().length).toBeGreaterThan(0);
    }
  });
});
