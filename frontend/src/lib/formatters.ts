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
  if (typeof value === 'string' && value.trim() === '') {
    return '—';
  }
  const numeric = typeof value === 'number' ? value : Number(value.trim());
  if (!Number.isFinite(numeric)) {
    return '—';
  }

  const bcp47 = normalizeLocale(locale);
  const formatter = new Intl.NumberFormat(bcp47, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const zeroFormatted = formatter.format(0);
  const absFormatted = formatter.format(Math.abs(numeric));

  if (absFormatted === zeroFormatted || numeric > 0) {
    return `+${absFormatted}%`;
  }
  return `\u2212${absFormatted}%`;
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
