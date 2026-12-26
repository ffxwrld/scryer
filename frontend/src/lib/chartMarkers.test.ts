import type { SeriesMarker, UTCTimestamp } from 'lightweight-charts';
import { describe, expect, it } from 'vitest';
import type { SecForm4TransactionDTO } from '../types/sec';
import { buildInsiderBuyChartMarkers, mergeChartMarkers } from './chartMarkers';

function makeForm4Tx(
  overrides: Partial<SecForm4TransactionDTO> = {},
): SecForm4TransactionDTO {
  return {
    id: 'tx-1',
    accession_number: '0000320193-26-000010',
    transaction_index: 0,
    symbol: 'AAPL',
    cik: '0000320193',
    insider_name: 'COOK TIMOTHY D',
    insider_title: 'Chief Executive Officer',
    is_director: true,
    is_officer: true,
    is_amendment: false,
    is_derivative: false,
    transaction_code: 'P',
    transaction_date: '2026-12-13',
    filing_accepted_at: 1797190245,
    shares: '1000.00000000',
    price_per_share: '185.50000000',
    total_value_usd: '185500.00000000',
    footnote_text: null,
    source_url: 'https://www.sec.gov/Archives/edgar/data/320193/000032019326000010/0000320193-26-000010-index.htm',
    ...overrides,
  };
}

describe('buildInsiderBuyChartMarkers', () => {
  it('filters strictly to non-derivative open-market purchases (code P) and renders gold arrowUp belowBar', () => {
    // 2026-12-13T00:00:00Z = 1797120000
    const dayStart = 1797120000;
    const loadedBars = new Set<number>([dayStart]);

    const openMarketBuy = makeForm4Tx({ id: 'buy-p', transaction_code: 'p', is_derivative: false });
    const sale = makeForm4Tx({ id: 'sale-s', transaction_code: 'S', is_derivative: false });
    const grant = makeForm4Tx({ id: 'grant-a', transaction_code: 'A', is_derivative: false });
    const derivBuy = makeForm4Tx({ id: 'deriv-p', transaction_code: 'P', is_derivative: true });

    const markers = buildInsiderBuyChartMarkers(
      [openMarketBuy, sale, grant, derivBuy],
      loadedBars,
      '1d',
    );

    expect(markers).toEqual([
      {
        time: dayStart as UTCTimestamp,
        position: 'belowBar',
        shape: 'arrowUp',
        color: '#EAB308',
        id: 'buy-p',
      },
    ]);
  });

  it('matches 1d UTC day exact bar and intraday earliest bar inside [dayStart, dayStart + 86400)', () => {
    // 2026-12-13 -> 1797120000 .. 1797206399
    // 2026-12-14 -> 1797206400 .. 1797292799
    const dec13Buy = makeForm4Tx({ id: 'dec13', transaction_date: '2026-12-13' });
    const dec14Buy = makeForm4Tx({ id: 'dec14', transaction_date: '2026-12-14' });
    const dec15Buy = makeForm4Tx({ id: 'dec15', transaction_date: '2026-12-15' });

    const intradayBars = new Set<number>([
      1797163260, // 2026-12-13T12:01:00Z
      1797163200, // 2026-12-13T12:00:00Z (earliest on Dec 13)
      1797166800, // 2026-12-13T13:00:00Z
      1797253200, // 2026-12-14T13:00:00Z (earliest on Dec 14)
    ]);

    for (const interval of ['1m', '5m', '15m', '1h'] as const) {
      const markers = buildInsiderBuyChartMarkers(
        [dec14Buy, dec15Buy, dec13Buy],
        intradayBars,
        interval,
      );
      expect(markers).toEqual([
        {
          time: 1797163200 as UTCTimestamp,
          position: 'belowBar',
          shape: 'arrowUp',
          color: '#EAB308',
          id: 'dec13',
        },
        {
          time: 1797253200 as UTCTimestamp,
          position: 'belowBar',
          shape: 'arrowUp',
          color: '#EAB308',
          id: 'dec14',
        },
      ]);
    }

    const dailyBars = new Set<number>([1797120000, 1797206400]);
    const dailyMarkers = buildInsiderBuyChartMarkers(
      [dec14Buy, dec13Buy],
      dailyBars,
      '1d',
    );
    expect(dailyMarkers.map((m) => [m.time, m.id])).toEqual([
      [1797120000, 'dec13'],
      [1797206400, 'dec14'],
    ]);
  });

  it('deduplicates same-bar insider buys by highest total_value_usd, then latest filing_accepted_at, then id', () => {
    const dayStart = 1797120000;
    const day2Start = 1797206400;
    const loadedBars = new Set<number>([dayStart, day2Start]);

    // Compare decimal strings accurately ("100000.00" > "95000.00", not lexicographical "9" > "1")
    const smallerVal = makeForm4Tx({
      id: 'tx-small',
      transaction_date: '2026-12-13',
      total_value_usd: '95000.00000000',
      filing_accepted_at: 1797199999,
    });
    const largerVal = makeForm4Tx({
      id: 'tx-large',
      transaction_date: '2026-12-13',
      total_value_usd: '100000.00000000',
      filing_accepted_at: 1797190000,
    });
    const nullVal = makeForm4Tx({
      id: 'tx-null',
      transaction_date: '2026-12-13',
      price_per_share: null,
      total_value_usd: null,
      filing_accepted_at: 1797199999,
    });

    // Equal total_value_usd on day 2 -> latest filing_accepted_at, then lexicographical id
    const tieOlder = makeForm4Tx({
      id: 'tx-z',
      transaction_date: '2026-12-14',
      total_value_usd: '50000.00000000',
      filing_accepted_at: 1797250000,
    });
    const tieNewerA = makeForm4Tx({
      id: 'tx-a',
      transaction_date: '2026-12-14',
      total_value_usd: '50000.00000000',
      filing_accepted_at: 1797260000,
    });
    const tieNewerB = makeForm4Tx({
      id: 'tx-b',
      transaction_date: '2026-12-14',
      total_value_usd: '50000.00000000',
      filing_accepted_at: 1797260000,
    });

    const markers = buildInsiderBuyChartMarkers(
      [tieOlder, tieNewerA, tieNewerB, nullVal, smallerVal, largerVal],
      loadedBars,
      '1d',
    );

    expect(markers.map((m) => [m.time, m.id])).toEqual([
      [dayStart, 'tx-large'],
      [day2Start, 'tx-b'],
    ]);
  });
});

describe('mergeChartMarkers', () => {
  it('merges anomaly (#F97316) and insider (#EAB308) markers sorted strictly ascending by time', () => {
    const anomalyMarkers: SeriesMarker<UTCTimestamp>[] = [
      {
        time: 1797163500 as UTCTimestamp,
        position: 'aboveBar',
        shape: 'circle',
        color: '#F97316',
        id: 'anom-later',
      },
      {
        time: 1797163200 as UTCTimestamp,
        position: 'aboveBar',
        shape: 'circle',
        color: '#F97316',
        id: 'anom-same',
      },
    ];

    const insiderMarkers: SeriesMarker<UTCTimestamp>[] = [
      {
        time: 1797163200 as UTCTimestamp,
        position: 'belowBar',
        shape: 'arrowUp',
        color: '#EAB308',
        id: 'insider-same',
      },
      {
        time: 1797163000 as UTCTimestamp,
        position: 'belowBar',
        shape: 'arrowUp',
        color: '#EAB308',
        id: 'insider-early',
      },
    ];

    const merged = mergeChartMarkers(anomalyMarkers, insiderMarkers);

    // Non-mutating & strictly non-decreasing time order
    expect(anomalyMarkers).toHaveLength(2);
    expect(insiderMarkers).toHaveLength(2);
    expect(merged).toEqual([
      {
        time: 1797163000 as UTCTimestamp,
        position: 'belowBar',
        shape: 'arrowUp',
        color: '#EAB308',
        id: 'insider-early',
      },
      {
        time: 1797163200 as UTCTimestamp,
        position: 'aboveBar',
        shape: 'circle',
        color: '#F97316',
        id: 'anom-same',
      },
      {
        time: 1797163200 as UTCTimestamp,
        position: 'belowBar',
        shape: 'arrowUp',
        color: '#EAB308',
        id: 'insider-same',
      },
      {
        time: 1797163500 as UTCTimestamp,
        position: 'aboveBar',
        shape: 'circle',
        color: '#F97316',
        id: 'anom-later',
      },
    ]);
  });
});
