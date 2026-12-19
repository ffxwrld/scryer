import type { CandleInterval, ChartCandle } from '../types/market';

export const INTERVAL_SECONDS: Record<CandleInterval, number> = {
  '1m': 60,
  '5m': 300,
  '15m': 900,
  '1h': 3600,
  '1d': 86400,
};

const FIXED_SCALE = 8;
const FIXED_BASE = 100_000_000n;
const DECIMAL_RE = /^(-)?(\d+)(?:\.(\d+))?$/;

export function parseFixed8(value: string): bigint {
  const match = DECIMAL_RE.exec(value.trim());
  if (!match) {
    throw new Error(`Invalid decimal string: ${value}`);
  }
  const sign = match[1] === '-' ? -1n : 1n;
  const intPart = BigInt(match[2] ?? '0');
  const rawFrac = match[3] ?? '';
  const padded = rawFrac.padEnd(FIXED_SCALE + 1, '0');
  let fracVal = BigInt(padded.slice(0, FIXED_SCALE));
  const roundDigit = padded[FIXED_SCALE];
  if (roundDigit !== undefined && roundDigit >= '5') {
    fracVal += 1n;
  }
  return sign * (intPart * FIXED_BASE + fracVal);
}

export function formatFixed8(scaled: bigint): string {
  const isNeg = scaled < 0n;
  const abs = isNeg ? -scaled : scaled;
  const intPart = abs / FIXED_BASE;
  const fracPart = (abs % FIXED_BASE).toString().padStart(FIXED_SCALE, '0');
  return `${isNeg ? '-' : ''}${intPart.toString()}.${fracPart}`;
}

export function maxDecimalStr(a: string, b: string): string {
  return parseFixed8(a) >= parseFixed8(b) ? a : b;
}

export function minDecimalStr(a: string, b: string): string {
  return parseFixed8(a) <= parseFixed8(b) ? a : b;
}

export function mergeLiveCandleIntoInterval(
  lastBar: ChartCandle | null,
  incoming1m: ChartCandle,
  interval: CandleInterval,
  last1mInBucket?: ChartCandle | null,
): ChartCandle | null {
  if (interval === '1m') {
    if (lastBar && incoming1m.time < lastBar.time) {
      return null;
    }
    return { ...incoming1m };
  }

  const intervalSec = INTERVAL_SECONDS[interval];
  const bucketTime = Math.floor(incoming1m.time / intervalSec) * intervalSec;

  if (lastBar && bucketTime < lastBar.time) {
    return null;
  }

  if (!lastBar || bucketTime > lastBar.time) {
    return {
      time: bucketTime,
      open: incoming1m.open,
      high: incoming1m.high,
      low: incoming1m.low,
      close: incoming1m.close,
      volume: formatFixed8(parseFixed8(incoming1m.volume)),
      is_closed: false,
    };
  }

  if (last1mInBucket && incoming1m.time < last1mInBucket.time) {
    return null;
  }

  let nextVolume = parseFixed8(lastBar.volume);
  if (last1mInBucket && last1mInBucket.time === incoming1m.time) {
    nextVolume = nextVolume - parseFixed8(last1mInBucket.volume) + parseFixed8(incoming1m.volume);
  } else {
    nextVolume = nextVolume + parseFixed8(incoming1m.volume);
  }
  if (nextVolume < 0n) {
    nextVolume = 0n;
  }

  return {
    time: bucketTime,
    open: lastBar.open,
    high: maxDecimalStr(lastBar.high, incoming1m.high),
    low: minDecimalStr(lastBar.low, incoming1m.low),
    close: incoming1m.close,
    volume: formatFixed8(nextVolume),
    is_closed: false,
  };
}
