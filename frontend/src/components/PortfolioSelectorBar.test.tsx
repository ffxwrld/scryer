import { fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { i18n } from '../i18n';
import type { PortfolioListItemDTO } from '../types/risk';
import { PortfolioSelectorBar } from './PortfolioSelectorBar';

const DEMO_PORTFOLIO: PortfolioListItemDTO = {
  id: '00000000-0000-4000-8000-000000000001',
  name: 'Scryer Demo Portfolio (PLN)',
  base_currency: 'PLN',
  is_demo: true,
  source_broker: 'demo',
  transaction_count: 6,
  created_at: 1734613200,
  is_owned_by_current_user: false,
};

const UNOWNED_SANDBOX_PORTFOLIO: PortfolioListItemDTO = {
  id: '11111111-1111-4111-8111-111111111111',
  name: 'Anonymous Sandbox Import',
  base_currency: 'PLN',
  is_demo: false,
  source_broker: 'xtb',
  transaction_count: 4,
  created_at: 1734650000,
  is_owned_by_current_user: false,
};

const OWNED_PRIVATE_PORTFOLIO: PortfolioListItemDTO = {
  id: '22222222-2222-4222-8222-222222222222',
  name: 'My Private IKE',
  base_currency: 'PLN',
  is_demo: false,
  source_broker: 'ibkr',
  transaction_count: 10,
  created_at: 1734700000,
  is_owned_by_current_user: true,
};

function renderBar(
  activePortfolioId: string,
  onDeletePortfolio?: (portfolioId: string) => void,
  deleting = false,
) {
  return render(
    <I18nextProvider i18n={i18n}>
      <PortfolioSelectorBar
        portfolios={[DEMO_PORTFOLIO, UNOWNED_SANDBOX_PORTFOLIO, OWNED_PRIVATE_PORTFOLIO]}
        activePortfolioId={activePortfolioId}
        loading={false}
        onSelectPortfolio={vi.fn()}
        onOpenImportModal={vi.fn()}
        onRefreshPortfolios={vi.fn()}
        onDeletePortfolio={onDeletePortfolio}
        deleting={deleting}
      />
    </I18nextProvider>,
  );
}

describe('PortfolioSelectorBar', () => {
  beforeEach(async () => {
    await i18n.changeLanguage('en');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('hides delete button when active portfolio is Demo or unowned', () => {
    const onDeletePortfolio = vi.fn();

    const { rerender } = renderBar(DEMO_PORTFOLIO.id, onDeletePortfolio);
    expect(screen.queryByTestId('delete-portfolio-btn')).not.toBeInTheDocument();

    rerender(
      <I18nextProvider i18n={i18n}>
        <PortfolioSelectorBar
          portfolios={[DEMO_PORTFOLIO, UNOWNED_SANDBOX_PORTFOLIO, OWNED_PRIVATE_PORTFOLIO]}
          activePortfolioId={UNOWNED_SANDBOX_PORTFOLIO.id}
          loading={false}
          onSelectPortfolio={vi.fn()}
          onOpenImportModal={vi.fn()}
          onRefreshPortfolios={vi.fn()}
          onDeletePortfolio={onDeletePortfolio}
        />
      </I18nextProvider>,
    );
    expect(screen.queryByTestId('delete-portfolio-btn')).not.toBeInTheDocument();
  });

  it('hides delete button when onDeletePortfolio callback is omitted', () => {
    renderBar(OWNED_PRIVATE_PORTFOLIO.id, undefined);
    expect(screen.queryByTestId('delete-portfolio-btn')).not.toBeInTheDocument();
  });

  it('shows inline Confirm / Cancel for owned private portfolio and never calls window.confirm', () => {
    const onDeletePortfolio = vi.fn();
    const windowConfirmSpy = vi.spyOn(window, 'confirm').mockImplementation(() => true);

    renderBar(OWNED_PRIVATE_PORTFOLIO.id, onDeletePortfolio);

    const deleteBtn = screen.getByTestId('delete-portfolio-btn');
    expect(deleteBtn).toBeInTheDocument();

    // First click opens inline confirmation (does not immediately delete)
    fireEvent.click(deleteBtn);
    expect(onDeletePortfolio).not.toHaveBeenCalled();
    expect(windowConfirmSpy).not.toHaveBeenCalled();

    const confirmBtn = screen.getByTestId('confirm-delete-portfolio-btn');
    const cancelBtn = screen.getByTestId('cancel-delete-portfolio-btn');
    expect(confirmBtn).toBeInTheDocument();
    expect(cancelBtn).toBeInTheDocument();

    // Clicking Cancel dismisses inline confirmation without deleting
    fireEvent.click(cancelBtn);
    expect(onDeletePortfolio).not.toHaveBeenCalled();
    expect(screen.queryByTestId('confirm-delete-portfolio-btn')).not.toBeInTheDocument();
    expect(screen.getByTestId('delete-portfolio-btn')).toBeInTheDocument();

    // Re-open and click Confirm -> calls onDeletePortfolio with portfolio ID
    fireEvent.click(screen.getByTestId('delete-portfolio-btn'));
    fireEvent.click(screen.getByTestId('confirm-delete-portfolio-btn'));

    expect(onDeletePortfolio).toHaveBeenCalledTimes(1);
    expect(onDeletePortfolio).toHaveBeenCalledWith(OWNED_PRIVATE_PORTFOLIO.id);
    expect(windowConfirmSpy).not.toHaveBeenCalled();
  });
});
