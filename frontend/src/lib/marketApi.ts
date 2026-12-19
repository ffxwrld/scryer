import type {
  ApiErrorPayload,
  CandleInterval,
  InstrumentsResponse,
  MarketCandlesResponse,
} from '../types/market';

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '';

export class MarketApiError extends Error {
  readonly errorCode: string;
  readonly meta: Record<string, unknown>;
  readonly status?: number;

  constructor(errorCode: string, meta: Record<string, unknown> = {}, status?: number) {
    super(errorCode);
    this.name = 'MarketApiError';
    this.errorCode = errorCode;
    this.meta = meta;
    this.status = status;
  }
}

async function parseErrorResponse(response: Response): Promise<MarketApiError> {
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

async function fetchJson<T>(url: string, signal?: AbortSignal): Promise<T> {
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
    throw await parseErrorResponse(response);
  }

  return (await response.json()) as T;
}

export function fetchInstruments(signal?: AbortSignal): Promise<InstrumentsResponse> {
  return fetchJson<InstrumentsResponse>(`${API_BASE}/api/v1/market/instruments`, signal);
}

export function fetchCandles(
  symbol: string,
  interval: CandleInterval,
  limit = 500,
  signal?: AbortSignal,
): Promise<MarketCandlesResponse> {
  const encodedSymbol = encodeURIComponent(symbol.trim().toUpperCase());
  const params = new URLSearchParams({
    interval,
    limit: String(limit),
  });
  return fetchJson<MarketCandlesResponse>(
    `${API_BASE}/api/v1/market/${encodedSymbol}/candles?${params.toString()}`,
    signal,
  );
}
