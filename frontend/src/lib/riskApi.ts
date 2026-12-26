import type { ApiErrorPayload } from '../types/market';
import type { PortfolioSummaryResponse } from '../types/portfolio';
import type {
  CsvImportResponse,
  PortfolioDeleteResponse,
  PortfolioListResponse,
  PortfolioRiskResponse,
  RebalanceRequest,
  RebalanceResponse,
  StressTestRequest,
  StressTestResponse,
} from '../types/risk';
import { getAccessToken, refreshAccessToken } from './authTokenStore';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

async function parseRiskErrorResponse(response: Response): Promise<MarketApiError> {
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

async function executeFetch(
  url: string,
  options: RequestInit & { signal?: AbortSignal },
  token: string | null,
): Promise<Response> {
  const headers = new Headers(options.headers);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  } else {
    headers.delete('Authorization');
  }

  try {
    return await fetch(url, {
      ...options,
      credentials: 'include',
      headers,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new MarketApiError('ERR_NETWORK', {});
  }
}

async function requestJson<T>(
  url: string,
  options: RequestInit & { signal?: AbortSignal } = {},
): Promise<T> {
  const initialToken = getAccessToken();
  const response = await executeFetch(url, options, initialToken);

  if (response.ok) {
    return (await response.json()) as T;
  }

  const parsedError = await parseRiskErrorResponse(response);

  if (response.status === 401 && parsedError.errorCode === 'ERR_INVALID_ACCESS_TOKEN') {
    const refreshedToken = await refreshAccessToken();
    if (refreshedToken) {
      const retryResponse = await executeFetch(url, options, refreshedToken);
      if (retryResponse.ok) {
        return (await retryResponse.json()) as T;
      }
      throw await parseRiskErrorResponse(retryResponse);
    }
  }

  throw parsedError;
}

export function fetchPortfolios(signal?: AbortSignal): Promise<PortfolioListResponse> {
  return requestJson<PortfolioListResponse>(`${API_BASE}/api/v1/portfolios`, {
    method: 'GET',
    signal,
  });
}

export function fetchPortfolioSummary(
  portfolioId: string,
  signal?: AbortSignal,
): Promise<PortfolioSummaryResponse> {
  const encodedId = encodeURIComponent(portfolioId);
  return requestJson<PortfolioSummaryResponse>(
    `${API_BASE}/api/v1/portfolio/${encodedId}/summary`,
    {
      method: 'GET',
      signal,
    },
  );
}

export function fetchPortfolioRisk(
  portfolioId: string,
  seed?: number | null,
  signal?: AbortSignal,
): Promise<PortfolioRiskResponse> {
  const encodedId = encodeURIComponent(portfolioId);
  const query =
    seed !== undefined && seed !== null && Number.isInteger(seed)
      ? `?seed=${encodeURIComponent(String(seed))}`
      : '';
  return requestJson<PortfolioRiskResponse>(`${API_BASE}/api/v1/portfolio/${encodedId}/risk${query}`, {
    method: 'GET',
    signal,
  });
}

export function runStressTest(
  portfolioId: string,
  payload: StressTestRequest,
  signal?: AbortSignal,
): Promise<StressTestResponse> {
  const encodedId = encodeURIComponent(portfolioId);
  return requestJson<StressTestResponse>(
    `${API_BASE}/api/v1/portfolio/${encodedId}/stress-test`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    },
  );
}

export function runRebalance(
  portfolioId: string,
  payload: RebalanceRequest,
  signal?: AbortSignal,
): Promise<RebalanceResponse> {
  const encodedId = encodeURIComponent(portfolioId);
  return requestJson<RebalanceResponse>(`${API_BASE}/api/v1/portfolio/${encodedId}/rebalance`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
    signal,
  });
}

export function importPortfolioCsv(
  formData: FormData,
  signal?: AbortSignal,
): Promise<CsvImportResponse> {
  return requestJson<CsvImportResponse>(`${API_BASE}/api/v1/portfolio/import/csv`, {
    method: 'POST',
    body: formData,
    signal,
  });
}

export function deletePortfolio(
  portfolioId: string,
  signal?: AbortSignal,
): Promise<PortfolioDeleteResponse> {
  const encodedId = encodeURIComponent(portfolioId);
  return requestJson<PortfolioDeleteResponse>(`${API_BASE}/api/v1/portfolio/${encodedId}`, {
    method: 'DELETE',
    signal,
  });
}
