import type { SeriesMarker, UTCTimestamp } from 'lightweight-charts';
import type { CandleInterval } from '../types/market';
import type { SecForm4TransactionDTO } from '../types/sec';
import { compareDecimalStrings } from './formatters';

const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const SECONDS_PER_DAY = 86_400;

function parseUtcDateStartSeconds(dateStr: string): number | null {
  const match = ISO_DATE_RE.exec(dateStr.trim());
  if (!match) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const ms = Date.UTC(year, month - 1, day);
  if (!Number.isFinite(ms)) {
    return null;
  }
  const check = new Date(ms);
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day
  ) {
    return null;
  }
  return Math.floor(ms / 1000);
}

function isHigherPriorityBuy(
  candidate: SecForm4TransactionDTO,
  incumbent: SecForm4TransactionDTO,
): boolean {
  const candHasVal = candidate.total_value_usd !== null;
  const incHasVal = incumbent.total_value_usd !== null;

  if (candHasVal && incHasVal) {
    const cmp = compareDecimalStrings(
      candidate.total_value_usd as string,
      incumbent.total_value_usd as string,
    );
    if (cmp !== null && cmp !== 0) {
      return cmp > 0;
    }
  } else if (candHasVal !== incHasVal) {
    return candHasVal;
  }

  if (candidate.filing_accepted_at !== incumbent.filing_accepted_at) {
    return candidate.filing_accepted_at > incumbent.filing_accepted_at;
  }
  return candidate.id > incumbent.id;
}

function findMatchedBarTime(
  sortedBarTimes: readonly number[],
  dayStartSec: number,
  interval: CandleInterval,
): number | null {
  const dayEndSec = dayStartSec + SECONDS_PER_DAY;
  if (interval === '1d') {
    for (const t of sortedBarTimes) {
      if (Math.floor(t / SECONDS_PER_DAY) * SECONDS_PER_DAY === dayStartSec) {
        return t;
      }
      if (t >= dayEndSec) {
        break;
      }
    }
    return null;
  }

  // Intraday ('1m', '5m', '15m', '1h'): earliest loaded bar inside [dayStartSec, dayStartSec + 86400)
  for (const t of sortedBarTimes) {
    if (t >= dayStartSec && t < dayEndSec) {
      return t;
    }
    if (t >= dayEndSec) {
      break;
    }
  }
  return null;
}

export function buildInsiderBuyChartMarkers(
  transactions: readonly SecForm4TransactionDTO[],
  loadedBarTimes: ReadonlySet<number>,
  interval: CandleInterval,
): SeriesMarker<UTCTimestamp>[] {
  if (transactions.length === 0 || loadedBarTimes.size === 0) {
    return [];
  }

  const sortedBarTimes = Array.from(loadedBarTimes)
    .filter((t) => Number.isFinite(t))
    .sort((a, b) => a - b);

  if (sortedBarTimes.length === 0) {
    return [];
  }

  const byBarTime = new Map<number, SecForm4TransactionDTO>();

  for (const tx of transactions) {
    if (tx.transaction_code.trim().toUpperCase() !== 'P' || tx.is_derivative !== false) {
      continue;
    }
    const dayStartSec = parseUtcDateStartSeconds(tx.transaction_date);
    if (dayStartSec === null) {
      continue;
    }
    const matchedBarTime = findMatchedBarTime(sortedBarTimes, dayStartSec, interval);
    if (matchedBarTime === null) {
      continue;
    }
    const existing = byBarTime.get(matchedBarTime);
    if (!existing || isHigherPriorityBuy(tx, existing)) {
      byBarTime.set(matchedBarTime, tx);
    }
  }

  const sortedEntries = Array.from(byBarTime.entries()).sort(([timeA], [timeB]) => timeA - timeB);

  return sortedEntries.map(([barTime, tx]) => ({
    time: barTime as UTCTimestamp,
    position: 'belowBar',
    shape: 'arrowUp',
    color: '#EAB308',
    id: tx.id,
  }));
}

export function mergeChartMarkers(
  anomalyMarkers: readonly SeriesMarker<UTCTimestamp>[],
  insiderMarkers: readonly SeriesMarker<UTCTimestamp>[],
): SeriesMarker<UTCTimestamp>[] {
  return [...anomalyMarkers, ...insiderMarkers].sort((a, b) => {
    const timeDiff = Number(a.time) - Number(b.time);
    if (timeDiff !== 0) {
      return timeDiff;
    }
    const posDiff = a.position.localeCompare(b.position);
    if (posDiff !== 0) {
      return posDiff;
    }
    return (a.id ?? '').localeCompare(b.id ?? '');
  });
}
