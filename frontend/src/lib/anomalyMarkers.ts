import type { SeriesMarker, UTCTimestamp } from 'lightweight-charts';
import type { AnomalyEventDTO, AnomalySeverity } from '../types/anomaly';
import type { CandleInterval } from '../types/market';
import { INTERVAL_SECONDS } from './candleBucket';

const SEVERITY_RANK: Record<AnomalySeverity, number> = {
  MEDIUM: 1,
  HIGH: 2,
  CRITICAL: 3,
};

function isHigherPriority(candidate: AnomalyEventDTO, incumbent: AnomalyEventDTO): boolean {
  const candRank = SEVERITY_RANK[candidate.severity];
  const incRank = SEVERITY_RANK[incumbent.severity];
  if (candRank !== incRank) {
    return candRank > incRank;
  }
  if (candidate.detected_at !== incumbent.detected_at) {
    return candidate.detected_at > incumbent.detected_at;
  }
  return candidate.id > incumbent.id;
}

export function buildAnomalyChartMarkers(
  anomalies: readonly AnomalyEventDTO[],
  loadedBarTimes: ReadonlySet<number>,
  interval: CandleInterval,
): SeriesMarker<UTCTimestamp>[] {
  if (anomalies.length === 0 || loadedBarTimes.size === 0) {
    return [];
  }

  const intervalSec = INTERVAL_SECONDS[interval];
  const byBucket = new Map<number, AnomalyEventDTO>();

  for (const anomaly of anomalies) {
    if (!Number.isFinite(anomaly.detected_at)) {
      continue;
    }
    const bucketTime = Math.floor(anomaly.detected_at / intervalSec) * intervalSec;
    if (!loadedBarTimes.has(bucketTime)) {
      continue;
    }
    const existing = byBucket.get(bucketTime);
    if (!existing || isHigherPriority(anomaly, existing)) {
      byBucket.set(bucketTime, anomaly);
    }
  }

  const sortedBuckets = Array.from(byBucket.entries()).sort(([timeA], [timeB]) => timeA - timeB);

  return sortedBuckets.map(([bucketTime, anomaly]) => ({
    time: bucketTime as UTCTimestamp,
    position: 'aboveBar',
    shape: 'circle',
    color: '#F97316',
    id: anomaly.id,
  }));
}
