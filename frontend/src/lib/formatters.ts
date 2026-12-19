import type { TimezoneMode } from '../types/market';

const DECIMAL_RE = /^(-)?(\d+)(?:\.(\d+))?$/;

export function normalizeLocale(locale: string): 'en-US' | 'pl-PL' {
  return locale.toLowerCase().startsWith('pl') ? 'pl-PL' : 'en-US';
}

function getLocaleSeparators(bcp47: 'en-US' | 'pl-PL'): { decimal: string } {
  const parts = new Intl.NumberFormat(bcp47).formatToParts(1.1);
  const decimalPart = parts.find((part) => part.type === 'decimal');
  return { decimal: decimalPart?.value ?? (bcp47 === 'pl-PL' ? ',' : '.') };
}

function roundDecimalParts(
  intDigits: string,
  fracDigits: string,
  targetDecimals: number,
): { intPart: bigint; fracPart: string } {
  if (targetDecimals <= 0) {
    let intVal = BigInt(intDigits);
    const firstDropped = fracDigits[0];
    if (firstDropped !== undefined && firstDropped >= '5') {
      intVal += 1n;
    }
    return { intPart: intVal, fracPart: '' };
  }

  const padded = fracDigits.padEnd(targetDecimals + 1, '0');
  const kept = padded.slice(0, targetDecimals);
  const nextDigit = padded[targetDecimals];
  let intVal = BigInt(intDigits);
  let roundedFracVal = BigInt(kept || '0');

  if (nextDigit !== undefined && nextDigit >= '5') {
    roundedFracVal += 1n;
    const base = 10n ** BigInt(targetDecimals);
    if (roundedFracVal >= base) {
      roundedFracVal -= base;
      intVal += 1n;
    }
  }

  return {
    intPart: intVal,
    fracPart: roundedFracVal.toString().padStart(targetDecimals, '0'),
  };
}

function inferPriceDecimals(intDigits: string, fracDigits: string): number {
  const trimmed = fracDigits.replace(/0+$/, '');
  if (trimmed.length === 0) {
    return 2;
  }
  const intVal = BigInt(intDigits);
  if (intVal >= 100n) {
    return Math.max(2, Math.min(4, trimmed.length));
  }
  if (intVal >= 1n) {
    return Math.max(2, Math.min(6, trimmed.length));
  }
  return Math.max(2, Math.min(8, trimmed.length));
}

function formatDecimalString(
  raw: string,
  locale: string,
  decimals?: number,
  maxTrimmedDecimals = 8,
): string {
  const normalizedInput = raw.trim();
  const match = DECIMAL_RE.exec(normalizedInput);
  if (!match) {
    return '—';
  }

  const isNegative = match[1] === '-';
  const intDigits = match[2] ?? '0';
  const fracDigits = match[3] ?? '';
  const bcp47 = normalizeLocale(locale);

  const targetDecimals =
    decimals !== undefined
      ? Math.max(0, Math.min(8, decimals))
      : Math.min(maxTrimmedDecimals, inferPriceDecimals(intDigits, fracDigits));

  const { intPart, fracPart } = roundDecimalParts(intDigits, fracDigits, targetDecimals);
  const intFormatted = new Intl.NumberFormat(bcp47, { useGrouping: true }).format(intPart);
  const { decimal } = getLocaleSeparators(bcp47);

  const isZero = intPart === 0n && /^0*$/.test(fracPart);
  const signPrefix = isNegative && !isZero ? '\u2212' : '';

  if (targetDecimals === 0) {
    return `${signPrefix}${intFormatted}`;
  }
  return `${signPrefix}${intFormatted}${decimal}${fracPart}`;
}

function formatSignedDecimalParts(
  raw: string,
  locale: string,
  decimals: number,
  signed: boolean,
): { formatted: string; isZero: boolean; isNegative: boolean } | null {
  const normalizedInput = raw.trim();
  const match = DECIMAL_RE.exec(normalizedInput);
  if (!match) {
    return null;
  }

  const isNegativeRaw = match[1] === '-';
  const intDigits = match[2] ?? '0';
  const fracDigits = match[3] ?? '';
  const bcp47 = normalizeLocale(locale);
  const clampedDecimals = Math.max(0, Math.min(8, decimals));

  const { intPart, fracPart } = roundDecimalParts(intDigits, fracDigits, clampedDecimals);
  const intFormatted = new Intl.NumberFormat(bcp47, { useGrouping: true }).format(intPart);
  const { decimal } = getLocaleSeparators(bcp47);

  const isZero = intPart === 0n && /^0*$/.test(fracPart);
  const isNegative = isNegativeRaw && !isZero;

  let signPrefix = '';
  if (isNegative) {
    signPrefix = '\u2212';
  } else if (signed) {
    signPrefix = '+';
  }

  const numberPart =
    clampedDecimals === 0 ? intFormatted : `${intFormatted}${decimal}${fracPart}`;

  return {
    formatted: `${signPrefix}${numberPart}`,
    isZero,
    isNegative,
  };
}

export function formatCurrencyAmount(
  value: string,
  currency: string,
  locale: string,
  decimals = 2,
): string {
  const result = formatSignedDecimalParts(value, locale, decimals, false);
  if (!result) {
    return '—';
  }
  const code = currency.trim().toUpperCase();
  return code ? `${result.formatted} ${code}` : result.formatted;
}

export function formatSignedCurrency(
  value: string,
  currency: string,
  locale: string,
  decimals = 2,
): string {
  const result = formatSignedDecimalParts(value, locale, decimals, true);
  if (!result) {
    return '—';
  }
  const code = currency.trim().toUpperCase();
  return code ? `${result.formatted} ${code}` : result.formatted;
}

export function formatQuantity(value: string, locale: string, maxDecimals = 8): string {
  const normalizedInput = value.trim();
  const match = DECIMAL_RE.exec(normalizedInput);
  if (!match) {
    return '—';
  }

  const isNegativeRaw = match[1] === '-';
  const intDigits = match[2] ?? '0';
  const fracDigits = match[3] ?? '';
  const bcp47 = normalizeLocale(locale);
  const clampedMax = Math.max(0, Math.min(8, maxDecimals));

  const { intPart, fracPart } = roundDecimalParts(intDigits, fracDigits, clampedMax);
  const trimmedFrac = fracPart.replace(/0+$/, '');
  const intFormatted = new Intl.NumberFormat(bcp47, { useGrouping: true }).format(intPart);
  const { decimal } = getLocaleSeparators(bcp47);

  const isZero = intPart === 0n && trimmedFrac.length === 0;
  const signPrefix = isNegativeRaw && !isZero ? '\u2212' : '';

  if (trimmedFrac.length === 0) {
    return `${signPrefix}${intFormatted}`;
  }
  return `${signPrefix}${intFormatted}${decimal}${trimmedFrac}`;
}

export function signOfDecimalString(raw: string | null | undefined): -1 | 0 | 1 | null {
  if (!raw) {
    return null;
  }
  const match = DECIMAL_RE.exec(raw.trim());
  if (!match) {
    return null;
  }
  const isNegative = match[1] === '-';
  const intPart = BigInt(match[2] ?? '0');
  const fracStr = match[3] ?? '';
  const hasNonZeroFrac = /[1-9]/.test(fracStr);
  if (intPart === 0n && !hasNonZeroFrac) {
    return 0;
  }
  return isNegative ? -1 : 1;
}

export function compareDecimalStrings(a: string, b: string): -1 | 0 | 1 | null {
  const ma = DECIMAL_RE.exec(a.trim());
  const mb = DECIMAL_RE.exec(b.trim());
  if (!ma || !mb) {
    return null;
  }
  const fracA = ma[3] ?? '';
  const fracB = mb[3] ?? '';
  const scale = Math.max(fracA.length, fracB.length);
  const scaledA =
    (ma[1] === '-' ? -1n : 1n) * BigInt(`${ma[2] ?? '0'}${fracA.padEnd(scale, '0')}`);
  const scaledB =
    (mb[1] === '-' ? -1n : 1n) * BigInt(`${mb[2] ?? '0'}${fracB.padEnd(scale, '0')}`);
  if (scaledA < scaledB) return -1;
  if (scaledA > scaledB) return 1;
  return 0;
}

export function formatPrice(value: string, locale: string, decimals?: number): string {
  return formatDecimalString(value, locale, decimals, 8);
}

export function formatVolume(value: string, locale: string): string {
  const normalizedInput = value.trim();
  const match = DECIMAL_RE.exec(normalizedInput);
  if (!match) {
    return '—';
  }
  const intDigits = match[2] ?? '0';
  const fracDigits = (match[3] ?? '').replace(/0+$/, '');
  const intVal = BigInt(intDigits);

  let targetDecimals = 2;
  if (intVal >= 1000n) {
    targetDecimals = 2;
  } else if (fracDigits.length > 2) {
    targetDecimals = Math.min(4, fracDigits.length);
  }

  return formatDecimalString(normalizedInput, locale, targetDecimals, 4);
}

export function formatPercent(value: string | number, locale: string): string {
  let raw: string;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) {
      return '—';
    }
    raw = Object.is(value, -0)
      ? '0'
      : new Intl.NumberFormat('en-US', {
          useGrouping: false,
          maximumFractionDigits: 12,
        }).format(value);
  } else {
    raw = value;
  }

  const result = formatSignedDecimalParts(raw, locale, 2, true);
  return result ? `${result.formatted}%` : '—';
}

export function formatTimestamp(
  unixSeconds: number,
  locale: string,
  tzMode: TimezoneMode,
): string {
  if (!Number.isFinite(unixSeconds)) {
    return '—';
  }

  const bcp47 = normalizeLocale(locale);
  return new Intl.DateTimeFormat(bcp47, {
    timeZone: tzMode === 'UTC' ? 'UTC' : undefined,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(unixSeconds * 1000));
}

export function formatChartTime(
  unixSeconds: number,
  locale: string,
  tzMode: TimezoneMode,
  includeDate = false,
): string {
  if (!Number.isFinite(unixSeconds)) {
    return '—';
  }
  const bcp47 = normalizeLocale(locale);
  return new Intl.DateTimeFormat(bcp47, {
    timeZone: tzMode === 'UTC' ? 'UTC' : undefined,
    ...(includeDate ? { month: '2-digit', day: '2-digit' } : {}),
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(unixSeconds * 1000));
}
