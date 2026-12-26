let accessToken: string | null = null;
let refreshHandler: (() => Promise<string | null>) | null = null;
let inFlightRefresh: Promise<string | null> | null = null;

export function getAccessToken(): string | null {
  return accessToken;
}

export function setAccessToken(token: string | null): void {
  accessToken = token;
}

export function clearAccessToken(): void {
  accessToken = null;
}

export function registerRefreshHandler(handler: (() => Promise<string | null>) | null): void {
  refreshHandler = handler;
}

export function refreshAccessToken(): Promise<string | null> {
  if (!refreshHandler) {
    return Promise.resolve(null);
  }
  if (inFlightRefresh) {
    return inFlightRefresh;
  }

  const pending = refreshHandler().finally(() => {
    if (inFlightRefresh === pending) {
      inFlightRefresh = null;
    }
  });
  inFlightRefresh = pending;
  return pending;
}
