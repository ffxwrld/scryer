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

interface RailItem {
  id: string;
  labelKey: string;
  icon: typeof CandlestickChart;
  active: boolean;
  plannedVersion?: 'v2' | 'v3';
}

const RAIL_ITEMS: readonly RailItem[] = [
  { id: 'terminal', labelKey: 'nav.terminal', icon: CandlestickChart, active: true },
  { id: 'portfolio', labelKey: 'nav.portfolio', icon: Briefcase, active: false, plannedVersion: 'v2' },
  { id: 'risk', labelKey: 'nav.riskLab', icon: ShieldAlert, active: false, plannedVersion: 'v2' },
  { id: 'sec', labelKey: 'nav.secRadar', icon: FileSearch, active: false, plannedVersion: 'v2' },
  { id: 'anomalies', labelKey: 'nav.anomalies', icon: Activity, active: false, plannedVersion: 'v2' },
  { id: 'research', labelKey: 'nav.research', icon: BrainCircuit, active: false, plannedVersion: 'v3' },
  { id: 'health', labelKey: 'nav.health', icon: HeartPulse, active: false, plannedVersion: 'v2' },
];

export function LeftRail() {
  const { t } = useTranslation();

  return (
    <nav
      aria-label={t('nav.terminal')}
      className="scryer-rail flex flex-row items-center justify-around border-t border-border bg-surface lg:flex-col lg:justify-start lg:gap-1 lg:border-t-0 lg:border-r lg:py-2"
    >
      {RAIL_ITEMS.map((item) => {
        const Icon = item.icon;
        const label = t(item.labelKey);
        const tooltip = item.active
          ? label
          : t(item.plannedVersion === 'v3' ? 'nav.comingInV3' : 'nav.comingInV2', { label });

        return (
          <button
            key={item.id}
            type="button"
            disabled={!item.active}
            aria-current={item.active ? 'page' : undefined}
            aria-label={tooltip}
            title={tooltip}
            className={
              item.active
                ? 'btn-terminal relative flex h-10 w-10 items-center justify-center rounded-xs bg-surface-selected text-text-primary lg:w-full lg:rounded-none lg:border-l-2 lg:border-accent'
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
