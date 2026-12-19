import type { ReadyResponse, SystemHealthResponse } from '../types/health';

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

export async function fetchSystemHealth(signal?: AbortSignal): Promise<SystemHealthResponse> {
  const response = await fetch(`${API_BASE}/api/v1/system/health`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
    signal,
  });

  if (!response.ok) {
    throw new Error(`System health request failed with status ${response.status}`);
  }

  const payload = (await response.json()) as SystemHealthResponse;
  return payload;
}
