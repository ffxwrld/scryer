import { describe, expect, it, vi } from 'vitest';
import { fetchReadyHealth } from './lib/healthApi';

describe('fetchReadyHealth', () => {
  it('fetches and returns readiness payload from /health/ready', async () => {
    const mockPayload = {
      status: 'ready' as const,
      service: 'scryer-backend',
      timestamp_utc: '2026-12-13T18:00:00Z',
      dependencies: {
        timescaledb: { status: 'up' as const, latency_ms: 1.2, detail: null },
        redis: { status: 'up' as const, latency_ms: 0.4, detail: null },
      },
    };

    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify(mockPayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const result = await fetchReadyHealth();

    expect(fetchSpy).toHaveBeenCalledWith(
      '/health/ready',
      expect.objectContaining({ method: 'GET' }),
    );
    expect(result.status).toBe('ready');
    expect(result.dependencies.timescaledb?.status).toBe('up');
    expect(result.dependencies.redis?.status).toBe('up');

    fetchSpy.mockRestore();
  });
});
