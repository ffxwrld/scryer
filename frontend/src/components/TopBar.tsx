import { useEffect, useRef, useState } from 'react';
import { LogIn, LogOut, PanelRightClose, PanelRightOpen, Shield } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { compareDecimalStrings, formatPercent, formatPrice } from '../lib/formatters';
import type { AuthUserDTO } from '../types/auth';
import type { CandleInterval, FeedStatus, InstrumentDTO } from '../types/market';

const INTERVALS: readonly CandleInterval[] = ['1m', '5m', '15m', '1h', '1d'];

export interface TopBarProps {
  instruments: readonly InstrumentDTO[];
  activeSymbol: string;
  activeInterval: CandleInterval;
  livePrice: string | null;
  barChangePercent: number | null;
  feedStatus: FeedStatus;
  intelCollapsed: boolean;
  user?: AuthUserDTO | null;
  onSelectSymbol: (symbol: string) => void;
  onSelectInterval: (interval: CandleInterval) => void;
  onToggleIntel: () => void;
  onOpenAuthModal?: () => void;
  onLogout?: () => void;
}

export function TopBar({
  instruments,
  activeSymbol,
  activeInterval,
  livePrice,
  barChangePercent,
  feedStatus,
  intelCollapsed,
  user,
  onSelectSymbol,
  onSelectInterval,
  onToggleIntel,
  onOpenAuthModal,
  onLogout,
}: TopBarProps) {
  const { t, i18n } = useTranslation();
  const [flash, setFlash] = useState<'up' | 'down' | null>(null);
  const prevPriceRef = useRef<string | null>(null);
  const prevSymbolRef = useRef<string>(activeSymbol);
  const flashTimerRef = useRef<number | null>(null);

  useEffect(() => {
    if (prevSymbolRef.current !== activeSymbol) {
      prevSymbolRef.current = activeSymbol;
      prevPriceRef.current = livePrice;
      setFlash(null);
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
        flashTimerRef.current = null;
      }
      return;
    }

    if (livePrice && prevPriceRef.current && livePrice !== prevPriceRef.current) {
      const cmp = compareDecimalStrings(livePrice, prevPriceRef.current);
      if (cmp !== null && cmp !== 0) {
        setFlash(cmp > 0 ? 'up' : 'down');
        if (flashTimerRef.current !== null) {
          window.clearTimeout(flashTimerRef.current);
        }
        flashTimerRef.current = window.setTimeout(() => {
          setFlash(null);
          flashTimerRef.current = null;
        }, 350);
      }
    }
    prevPriceRef.current = livePrice;
  }, [activeSymbol, livePrice]);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
    };
  }, []);

  const activeInstrument = instruments.find((inst) => inst.symbol === activeSymbol);
  const sessionLabel =
    activeInstrument?.asset_class === 'equity'
      ? t('topbar.sessionEquity')
      : t('topbar.sessionCrypto247');

  const isStale = feedStatus === 'STALE';
  const formattedPrice = livePrice ? formatPrice(livePrice, i18n.language) : '—';
  const formattedChange =
    barChangePercent !== null ? formatPercent(barChangePercent, i18n.language) : '—';
  const changeColor =
    barChangePercent === null
      ? 'text-text-muted'
      : barChangePercent >= 0
        ? 'text-up'
        : 'text-down';

  return (
    <header className="scryer-topbar flex h-11 items-center justify-between gap-3 border-b border-border bg-surface-elevated px-3">
      <div className="flex min-w-0 items-center gap-3 overflow-x-auto">
        <div
          role="group"
          aria-label={t('topbar.selectSymbolAria')}
          className="inline-flex shrink-0 items-center gap-1"
        >
          {(instruments.length > 0
            ? instruments
            : [
                {
                  symbol: 'BTCUSDT',
                  asset_class: 'crypto' as const,
                  base_currency: 'BTC',
                  quote_currency: 'USDT',
                },
                {
                  symbol: 'ETHUSDT',
                  asset_class: 'crypto' as const,
                  base_currency: 'ETH',
                  quote_currency: 'USDT',
                },
              ]
          ).map((inst) => {
            const isSelected = inst.symbol === activeSymbol;
            return (
              <button
                key={inst.symbol}
                type="button"
                data-testid={`symbol-btn-${inst.symbol}`}
                aria-pressed={isSelected}
                onClick={() => onSelectSymbol(inst.symbol)}
                className={`num-mono rounded-xs px-2.5 py-1 text-xs font-semibold tracking-[0.02em] ${
                  isSelected
                    ? 'border-b-2 border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface text-text-secondary'
                }`}
              >
                {inst.symbol}
              </button>
            );
          })}
        </div>

        <span
          data-testid="topbar-session-badge"
          className="hidden shrink-0 rounded-xs bg-accent-tint px-1.5 py-0.5 text-[11px] font-medium uppercase tracking-[0.06em] text-accent sm:inline-block"
        >
          {sessionLabel}
        </span>

        <span className="h-4 w-px shrink-0 bg-border" aria-hidden="true" />

        <div
          data-flash={flash ?? undefined}
          className={`tick-cell flex shrink-0 items-baseline gap-2 rounded-xs px-2 py-0.5 ${
            isStale ? 'text-stale-text' : ''
          }`}
        >
          <span
            data-testid="top-bar-price"
            className={`num-mono text-xl font-semibold leading-[1.15] sm:text-2xl ${
              isStale ? 'text-stale-text' : 'text-text-primary'
            }`}
          >
            {formattedPrice}
          </span>
          <span className={`num-mono text-xs font-medium ${changeColor}`}>{formattedChange}</span>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <div
          role="group"
          aria-label={t('topbar.intervalGroupAria')}
          className="inline-flex items-center rounded-xs border border-border bg-canvas p-0.5"
        >
          {INTERVALS.map((iv) => {
            const isSelected = iv === activeInterval;
            return (
              <button
                key={iv}
                type="button"
                data-testid={`interval-btn-${iv}`}
                aria-pressed={isSelected}
                onClick={() => onSelectInterval(iv)}
                className={`num-mono rounded-xs px-2 py-1 text-xs font-medium ${
                  isSelected
                    ? 'border-b-2 border-accent bg-surface-selected text-text-primary'
                    : 'hover-surface text-text-secondary'
                }`}
              >
                {iv}
              </button>
            );
          })}
        </div>

        {(user || onOpenAuthModal) && (
          <>
            <span className="h-4 w-px shrink-0 bg-border" aria-hidden="true" />
            {user ? (
              <div className="flex items-center gap-1.5">
                <span
                  data-testid="topbar-user-email"
                  title={user.email}
                  className="num-mono hidden max-w-[160px] truncate rounded-xs border border-border bg-canvas px-2 py-1 text-[11px] font-medium text-text-primary md:inline-block"
                >
                  {user.email}
                </span>
                {user.role === 'admin' && (
                  <span
                    data-testid="topbar-admin-badge"
                    className="inline-flex items-center gap-1 rounded-xs border border-accent/50 bg-accent-tint px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-[0.06em] text-accent"
                  >
                    <Shield size={11} strokeWidth={1.75} aria-hidden="true" />
                    <span>{t('topbar.adminBadge')}</span>
                  </span>
                )}
                {onLogout && (
                  <button
                    type="button"
                    data-testid="topbar-signout-btn"
                    onClick={onLogout}
                    aria-label={t('topbar.signOut')}
                    title={t('topbar.signOut')}
                    className="btn-terminal hover-surface inline-flex h-7 items-center gap-1 rounded-sm border border-border bg-surface px-2 text-xs font-medium text-text-secondary hover:text-text-primary"
                  >
                    <LogOut size={13} strokeWidth={1.75} aria-hidden="true" />
                    <span className="hidden sm:inline">{t('topbar.signOut')}</span>
                  </button>
                )}
              </div>
            ) : (
              onOpenAuthModal && (
                <button
                  type="button"
                  data-testid="topbar-signin-btn"
                  onClick={onOpenAuthModal}
                  className="btn-terminal hover-surface inline-flex h-7 items-center gap-1.5 rounded-sm border border-border-strong bg-surface px-2.5 text-xs font-medium text-text-primary hover:border-accent"
                >
                  <LogIn size={13} strokeWidth={1.75} className="text-accent" aria-hidden="true" />
                  <span>{t('topbar.signIn')}</span>
                </button>
              )
            )}
          </>
        )}

        <button
          type="button"
          data-testid="toggle-intel-btn"
          onClick={onToggleIntel}
          aria-expanded={!intelCollapsed}
          aria-label={
            intelCollapsed ? t('topbar.expandIntelPanel') : t('topbar.collapseIntelPanel')
          }
          title={intelCollapsed ? t('topbar.expandIntelPanel') : t('topbar.collapseIntelPanel')}
          className="btn-terminal hover-surface flex h-7 w-7 items-center justify-center rounded-sm border border-border bg-surface text-text-secondary hover:text-text-primary"
        >
          {intelCollapsed ? (
            <PanelRightOpen size={16} strokeWidth={1.75} aria-hidden="true" />
          ) : (
            <PanelRightClose size={16} strokeWidth={1.75} aria-hidden="true" />
          )}
        </button>
      </div>
    </header>
  );
}
