import type { AnomalyListResponse, AnomalySeverity } from '../types/anomaly';
import type { ApiErrorPayload } from '../types/market';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

export interface FetchAnomaliesParams {
  symbol?: string;
  severity?: AnomalySeverity;
  limit?: number;
}

async function parseAnomalyErrorResponse(response: Response): Promise<MarketApiError> {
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

export async function fetchAnomalies(
  params?: FetchAnomaliesParams,
  signal?: AbortSignal,
): Promise<AnomalyListResponse> {
  const search = new URLSearchParams();
  if (params?.symbol && params.symbol.trim().length > 0) {
    search.set('symbol', params.symbol.trim().toUpperCase());
  }
  if (params?.severity) {
    search.set('severity', params.severity);
  }
  if (params?.limit !== undefined) {
    search.set('limit', String(params.limit));
  }

  const query = search.toString();
  const url = `${API_BASE}/api/v1/anomalies${query ? `?${query}` : ''}`;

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
    throw await parseAnomalyErrorResponse(response);
  }

  return (await response.json()) as AnomalyListResponse;
}
