import { describe, expect, it } from 'vitest';
import type { ChartCandle } from '../types/market';
import { mergeLiveCandleIntoInterval } from './candleBucket';

function makeCandle(
  time: number,
  open: string,
  high: string,
  low: string,
  close: string,
  volume: string,
  is_closed = false,
): ChartCandle {
  return { time, open, high, low, close, volume, is_closed };
}

describe('mergeLiveCandleIntoInterval', () => {
  const t1200 = 1797163200; // 2026-12-13T12:00:00Z (multiple of 86400)

  it('handles 1m happy path, live overwrite, and rejects out-of-order ticks', () => {
    const bar1 = makeCandle(t1200, '94000.00000000', '94010.00000000', '93990.00000000', '94005.00000000', '1.25000000');
    expect(mergeLiveCandleIntoInterval(null, bar1, '1m')).toEqual(bar1);

    const bar1Updated = makeCandle(t1200, '94000.00000000', '94020.00000000', '93990.00000000', '94015.00000000', '2.50000000', true);
    expect(mergeLiveCandleIntoInterval(bar1, bar1Updated, '1m')).toEqual(bar1Updated);

    const older = makeCandle(t1200 - 60, '93900.00000000', '93910.00000000', '93890.00000000', '93905.00000000', '0.50000000');
    expect(mergeLiveCandleIntoInterval(bar1Updated, older, '1m')).toBeNull();
  });

  it('aggregates 1m ticks into 5m buckets and replaces open-minute volume via last1mInBucket', () => {
    const bucketBar = makeCandle(
      t1200,
      '100.00000000',
      '105.00000000',
      '99.00000000',
      '104.00000000',
      '10.30000000',
      false,
    );
    const prevMin2 = makeCandle(
      t1200 + 120,
      '102.00000000',
      '105.00000000',
      '101.00000000',
      '104.00000000',
      '0.30000000',
      false,
    );

    // Same minute update replaces 0.30000000 with 0.75000000 without double-counting
    const updatedMin2 = makeCandle(
      t1200 + 120,
      '102.00000000',
      '107.00000000',
      '98.50000000',
      '106.25000000',
      '0.75000000',
      true,
    );
    const mergedSameMin = mergeLiveCandleIntoInterval(bucketBar, updatedMin2, '5m', prevMin2);
    expect(mergedSameMin).toEqual({
      time: t1200,
      open: '100.00000000',
      high: '107.00000000',
      low: '98.50000000',
      close: '106.25000000',
      volume: '10.75000000',
      is_closed: false,
    });

    // Next minute inside same 5m bucket adds its volume cleanly with exact decimal math
    const min3 = makeCandle(
      t1200 + 180,
      '106.25000000',
      '106.50000000',
      '105.00000000',
      '105.50000000',
      '0.00000001',
      false,
    );
    const mergedNextMin = mergeLiveCandleIntoInterval(mergedSameMin, min3, '5m', updatedMin2);
    expect(mergedNextMin).toEqual({
      time: t1200,
      open: '100.00000000',
      high: '107.00000000',
      low: '98.50000000',
      close: '105.50000000',
      volume: '10.75000001',
      is_closed: false,
    });

    // Next 5m bucket rollover
    const min5 = makeCandle(
      t1200 + 300,
      '105.50000000',
      '108.00000000',
      '105.00000000',
      '107.00000000',
      '2.00000000',
      false,
    );
    const rolled = mergeLiveCandleIntoInterval(mergedNextMin, min5, '5m', min3);
    expect(rolled).toEqual({
      time: t1200 + 300,
      open: '105.50000000',
      high: '108.00000000',
      low: '105.00000000',
      close: '107.00000000',
      volume: '2.00000000',
      is_closed: false,
    });
  });

  it('aggregates correctly into 15m, 1h, and 1d buckets', () => {
    const start1m = makeCandle(t1200, '200.00000000', '205.00000000', '198.00000000', '202.00000000', '1.10000000');

    // 15m bucket
    const bar15m = mergeLiveCandleIntoInterval(null, start1m, '15m');
    expect(bar15m?.time).toBe(Math.floor(t1200 / 900) * 900);
    const tick14m = makeCandle(t1200 + 14 * 60, '202.00000000', '210.00000000', '197.00000000', '209.00000000', '2.20000000');
    const updated15m = mergeLiveCandleIntoInterval(bar15m, tick14m, '15m', start1m);
    expect(updated15m?.high).toBe('210.00000000');
    expect(updated15m?.low).toBe('197.00000000');
    expect(updated15m?.close).toBe('209.00000000');
    expect(updated15m?.volume).toBe('3.30000000');

    // 1h bucket
    const bar1h = mergeLiveCandleIntoInterval(null, start1m, '1h');
    expect(bar1h?.time).toBe(Math.floor(t1200 / 3600) * 3600);
    const tick45m = makeCandle(t1200 + 45 * 60, '203.00000000', '215.00000000', '195.00000000', '212.00000000', '4.00000000');
    const updated1h = mergeLiveCandleIntoInterval(bar1h, tick45m, '1h', start1m);
    expect(updated1h?.volume).toBe('5.10000000');

    // 1d bucket
    const bar1d = mergeLiveCandleIntoInterval(null, start1m, '1d');
    const expectedDayStart = Math.floor(t1200 / 86400) * 86400;
    expect(bar1d?.time).toBe(expectedDayStart);
    const tick3hLater = makeCandle(t1200 + 3 * 3600, '212.00000000', '220.00000000', '190.00000000', '218.00000000', '3.00000000');
    const updated1d = mergeLiveCandleIntoInterval(bar1d, tick3hLater, '1d', start1m);
    expect(updated1d?.time).toBe(expectedDayStart);
    expect(updated1d?.volume).toBe('4.10000000');
  });

  it('rejects out-of-order timestamps in higher intervals', () => {
    const bucketBar = makeCandle(t1200, '100.00000000', '105.00000000', '99.00000000', '104.00000000', '5.00000000');
    const olderBucketTick = makeCandle(t1200 - 60, '99.00000000', '100.00000000', '98.00000000', '99.50000000', '1.00000000');
    expect(mergeLiveCandleIntoInterval(bucketBar, olderBucketTick, '5m')).toBeNull();

    const last1m = makeCandle(t1200 + 180, '103.00000000', '104.00000000', '102.00000000', '103.50000000', '1.00000000');
    const staleInBucket = makeCandle(t1200 + 120, '101.00000000', '102.00000000', '100.00000000', '101.50000000', '1.00000000');
    expect(mergeLiveCandleIntoInterval(bucketBar, staleInBucket, '5m', last1m)).toBeNull();
  });
});
