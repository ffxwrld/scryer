import type { ApiErrorPayload } from '../types/market';
import type {
  ResearchBriefRequest,
  ResearchBriefResponse,
  ResearchLang,
} from '../types/research';
import { MarketApiError } from './marketApi';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

async function parseResearchErrorResponse(response: Response): Promise<MarketApiError> {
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

export async function fetchCachedResearchBrief(
  symbol: string,
  lang: ResearchLang,
  signal?: AbortSignal,
): Promise<ResearchBriefResponse | null> {
  const encodedSymbol = encodeURIComponent(symbol.trim().toUpperCase());
  const params = new URLSearchParams({ lang });
  const url = `${API_BASE}/api/v1/research/${encodedSymbol}/brief?${params.toString()}`;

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
    const apiError = await parseResearchErrorResponse(response);
    if (response.status === 404 && apiError.errorCode === 'ERR_BRIEF_NOT_CACHED') {
      return null;
    }
    throw apiError;
  }

  return (await response.json()) as ResearchBriefResponse;
}

export async function generateResearchBrief(
  symbol: string,
  payload: ResearchBriefRequest,
  signal?: AbortSignal,
): Promise<ResearchBriefResponse> {
  const encodedSymbol = encodeURIComponent(symbol.trim().toUpperCase());
  const url = `${API_BASE}/api/v1/research/${encodedSymbol}/brief`;

  let response: Response;
  try {
    response = await fetch(url, {
      method: 'POST',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(payload),
      signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    throw new MarketApiError('ERR_NETWORK', {});
  }

  if (!response.ok) {
    throw await parseResearchErrorResponse(response);
  }

  return (await response.json()) as ResearchBriefResponse;
}
