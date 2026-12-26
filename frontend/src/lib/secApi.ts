import type { ApiErrorPayload } from '../types/market';
import type { SecClusterListResponse, SecForm4ListResponse } from '../types/sec';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

export interface FetchSecForm4Params {
  symbol?: string;
  code?: string;
  limit?: number;
}

export interface FetchSecClustersParams {
  symbol?: string;
  days?: number;
}

async function parseSecErrorResponse(response: Response): Promise<MarketApiError> {
  try {
    const body = (await response.json()) as Partial<ApiErrorPayload>;
    if (typeof body.error_code === 'string' && body.error_code.length > 0) {
      const meta =
        body.meta && typeof body.meta === 'object' && !Array.isArray(body.meta)
          ? body.meta
          : {};
      return new MarketApiError(body.error_code, meta, response.status);
    }
  } catch {
    // Non-JSON error response falls through to ERR_HTTP_ERROR
  }
  return new MarketApiError('ERR_HTTP_ERROR', { status: response.status }, response.status);
}

async function fetchSecJson<T>(url: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      method: 'GET',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new MarketApiError('ERR_NETWORK', {});
  }

  if (!response.ok) {
    throw await parseSecErrorResponse(response);
  }

  return (await response.json()) as T;
}

export function fetchSecForm4(
  params?: FetchSecForm4Params,
  signal?: AbortSignal,
): Promise<SecForm4ListResponse> {
  const search = new URLSearchParams();
  if (params?.symbol && params.symbol.trim().length > 0) {
    search.set('symbol', params.symbol.trim().toUpperCase());
  }
  if (params?.code && params.code.trim().length > 0) {
    search.set('code', params.code.trim().toUpperCase());
  }
  if (params?.limit !== undefined) {
    search.set('limit', String(params.limit));
  }

  const query = search.toString();
  const url = `${API_BASE}/api/v1/sec/form4${query ? `?${query}` : ''}`;
  return fetchSecJson<SecForm4ListResponse>(url, signal);
}

export function fetchSecClusters(
  params?: FetchSecClustersParams,
  signal?: AbortSignal,
): Promise<SecClusterListResponse> {
  const search = new URLSearchParams();
  if (params?.symbol && params.symbol.trim().length > 0) {
    search.set('symbol', params.symbol.trim().toUpperCase());
  }
  if (params?.days !== undefined) {
    search.set('days', String(params.days));
  }

  const query = search.toString();
  const url = `${API_BASE}/api/v1/sec/clusters${query ? `?${query}` : ''}`;
  return fetchSecJson<SecClusterListResponse>(url, signal);
}
