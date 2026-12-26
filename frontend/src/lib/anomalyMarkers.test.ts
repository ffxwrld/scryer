import { describe, expect, it } from 'vitest';
import type { AnomalyEventDTO } from '../types/anomaly';
import { buildAnomalyChartMarkers } from './anomalyMarkers';

function makeAnomaly(overrides: Partial<AnomalyEventDTO> = {}): AnomalyEventDTO {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    detected_at: 1797163245,
    symbol: 'BTCUSDT',
    anomaly_type: 'VOLUME_SPIKE',
    severity: 'MEDIUM',
    z_score: '3.5000',
    metric_value: '250.00000000',
    baseline_mean: '50.00000000',
    baseline_std: '57.14285714',
    metadata: {},
    delivery_status: 'SENT',
    ...overrides,
  };
}

describe('buildAnomalyChartMarkers', () => {
  it('aligns detected_at to interval buckets across 1m/5m/15m/1h/1d', () => {
    // 2026-12-13T12:07:45Z -> 1797163665
    // 1m: 1797163620, 5m: 1797163500, 15m: 1797163200, 1h: 1797163200, 1d: 1797120000
    const ts = 1797163665;
    const expectedByInterval = {
      '1m': Math.floor(ts / 60) * 60,
      '5m': Math.floor(ts / 300) * 300,
      '15m': Math.floor(ts / 900) * 900,
      '1h': Math.floor(ts / 3600) * 3600,
      '1d': Math.floor(ts / 86400) * 86400,
    } as const;

    const anomaly = makeAnomaly({ detected_at: ts });

    (Object.keys(expectedByInterval) as Array<keyof typeof expectedByInterval>).forEach(
      (interval) => {
        const expectedTime = expectedByInterval[interval];
        const markers = buildAnomalyChartMarkers(
          [anomaly],
          new Set<number>([expectedTime]),
          interval,
        );
        expect(markers).toHaveLength(1);
        expect(markers[0]).toEqual({
          time: expectedTime,
          position: 'aboveBar',
          shape: 'circle',
          color: '#F97316',
          id: anomaly.id,
        });
      },
    );
  });

  it('filters out anomalies whose aligned bucket is not in loadedBarTimes', () => {
    const a1 = makeAnomaly({ id: 'id-1', detected_at: 1797163210 }); // bucket 1797163200
    const a2 = makeAnomaly({ id: 'id-2', detected_at: 1797163290 }); // bucket 1797163260

    const markers = buildAnomalyChartMarkers(
      [a1, a2],
      new Set<number>([1797163260]),
      '1m',
    );

    expect(markers).toHaveLength(1);
    expect(markers[0]?.id).toBe('id-2');
    expect(markers[0]?.time).toBe(1797163260);
  });

  it('deduplicates same-bucket anomalies by severity (CRITICAL > HIGH > MEDIUM) and sorts ascending', () => {
    // Both land in 5m bucket 1797163500
    const medLater = makeAnomaly({
      id: 'id-med',
      detected_at: 1797163550,
      severity: 'MEDIUM',
    });
    const critEarlier = makeAnomaly({
      id: 'id-crit',
      detected_at: 1797163510,
      severity: 'CRITICAL',
    });
    const highMid = makeAnomaly({
      id: 'id-high',
      detected_at: 1797163540,
      severity: 'HIGH',
    });

    // Earlier bucket 1797163200 (passed out of order to verify ascending sort)
    const earlierBucket = makeAnomaly({
      id: 'id-earlier',
      detected_at: 1797163225,
      severity: 'HIGH',
    });

    // Same-severity tie-break in bucket 1797163800: latest detected_at, then lexicographical id
    const tieOlder = makeAnomaly({
      id: 'id-z',
      detected_at: 1797163810,
      severity: 'HIGH',
    });
    const tieNewerA = makeAnomaly({
      id: 'id-a',
      detected_at: 1797163850,
      severity: 'HIGH',
    });
    const tieNewerB = makeAnomaly({
      id: 'id-b',
      detected_at: 1797163850,
      severity: 'HIGH',
    });

    const markers = buildAnomalyChartMarkers(
      [tieOlder, tieNewerA, tieNewerB, medLater, critEarlier, highMid, earlierBucket],
      new Set<number>([1797163200, 1797163500, 1797163800]),
      '5m',
    );

    expect(markers.map((m) => [m.time, m.id])).toEqual([
      [1797163200, 'id-earlier'],
      [1797163500, 'id-crit'],
      [1797163800, 'id-b'],
    ]);
    for (const marker of markers) {
      expect(marker.color).toBe('#F97316');
      expect(marker.shape).toBe('circle');
      expect(marker.position).toBe('aboveBar');
    }
  });
});
