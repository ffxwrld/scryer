import type { ApiErrorPayload } from '../types/market';
import type { FxLatestResponse, PortfolioSummaryResponse } from '../types/portfolio';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

async function parsePortfolioErrorResponse(response: Response): Promise<MarketApiError> {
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

async function fetchPortfolioJson<T>(url: string, signal?: AbortSignal): Promise<T> {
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
    throw await parsePortfolioErrorResponse(response);
  }

  return (await response.json()) as T;
}

export function fetchDemoPortfolioSummary(signal?: AbortSignal): Promise<PortfolioSummaryResponse> {
  return fetchPortfolioJson<PortfolioSummaryResponse>(
    `${API_BASE}/api/v1/portfolio/demo/summary`,
    signal,
  );
}

export function fetchLatestFxRates(signal?: AbortSignal): Promise<FxLatestResponse> {
  return fetchPortfolioJson<FxLatestResponse>(`${API_BASE}/api/v1/fx/latest`, signal);
}
