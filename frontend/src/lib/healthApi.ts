import type { ReadyResponse } from '../types/health';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

export async function fetchReadyHealth(signal?: AbortSignal): Promise<ReadyResponse> {
  const response = await fetch(`${API_BASE}/health/ready`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  });

  const payload = (await response.json()) as ReadyResponse;
  return payload;
}
