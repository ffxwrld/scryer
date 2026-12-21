import {
  Activity,
  BrainCircuit,
  Briefcase,
  CandlestickChart,
  FileSearch,
  HeartPulse,
  ShieldAlert,
} from 'lucide-react';
import { useTranslation } from 'react-i18next';

export type ActiveView = 'terminal' | 'risk';

interface RailItem {
  id: string;
  labelKey: string;
  icon: typeof CandlestickChart;
  enabled: boolean;
  plannedVersion?: 'v2' | 'v3';
}

const RAIL_ITEMS: readonly RailItem[] = [
  { id: 'terminal', labelKey: 'nav.terminal', icon: CandlestickChart, enabled: true },
  { id: 'portfolio', labelKey: 'nav.portfolio', icon: Briefcase, enabled: false, plannedVersion: 'v2' },
  { id: 'risk', labelKey: 'nav.riskLab', icon: ShieldAlert, enabled: true },
  { id: 'sec', labelKey: 'nav.secRadar', icon: FileSearch, enabled: false, plannedVersion: 'v2' },
  { id: 'anomalies', labelKey: 'nav.anomalies', icon: Activity, enabled: false, plannedVersion: 'v2' },
  { id: 'research', labelKey: 'nav.research', icon: BrainCircuit, enabled: false, plannedVersion: 'v3' },
  { id: 'health', labelKey: 'nav.health', icon: HeartPulse, enabled: false, plannedVersion: 'v2' },
];

export interface LeftRailProps {
  activeView?: ActiveView;
  onSelectView?: (view: ActiveView) => void;
}

export function LeftRail({ activeView = 'terminal', onSelectView }: LeftRailProps) {
  const { t } = useTranslation();

  return (
    <nav
      aria-label={t('nav.terminal')}
      className="scryer-rail flex flex-row items-center justify-around border-t border-border bg-surface lg:flex-col lg:justify-start lg:gap-1 lg:border-t-0 lg:border-r lg:py-2"
    >
      {RAIL_ITEMS.map((item) => {
        const Icon = item.icon;
        const label = t(item.labelKey);
        const tooltip = item.enabled
          ? label
          : t(item.plannedVersion === 'v3' ? 'nav.comingInV3' : 'nav.comingInV2', { label });
        const isCurrent = item.enabled && item.id === activeView;

        return (
          <button
            key={item.id}
            type="button"
            data-testid={`rail-btn-${item.id}`}
            disabled={!item.enabled}
            aria-current={isCurrent ? 'page' : undefined}
            aria-label={tooltip}
            title={tooltip}
            onClick={() => {
              if (item.id === 'terminal' || item.id === 'risk') {
                onSelectView?.(item.id);
              }
            }}
            className={
              isCurrent
                ? 'btn-terminal relative flex h-10 w-10 items-center justify-center rounded-xs border-t-2 border-accent bg-surface-selected text-text-primary lg:w-full lg:rounded-none lg:border-t-0 lg:border-l-2 lg:border-accent'
                : item.enabled
                  ? 'btn-terminal hover-surface flex h-10 w-10 items-center justify-center rounded-xs text-text-secondary hover:text-text-primary lg:w-full lg:rounded-none'
                  : 'flex h-10 w-10 cursor-not-allowed items-center justify-center rounded-xs text-text-disabled lg:w-full lg:rounded-none'
            }
          >
            <Icon size={18} strokeWidth={1.75} aria-hidden="true" />
          </button>
        );
      })}
    </nav>
  );
}
