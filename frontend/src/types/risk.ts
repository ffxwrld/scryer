import type { components } from './api.generated';

export type PortfolioListItemDTO = components['schemas']['PortfolioListItemDTO'];
export type PortfolioListResponse = components['schemas']['PortfolioListResponse'];
export type BrokerSource = PortfolioListItemDTO['source_broker'];

export type CorrelationMatrixDTO = components['schemas']['CorrelationMatrixDTO'];
export type PortfolioRiskResponse = components['schemas']['PortfolioRiskResponse'];

export type CustomShocksDTO = components['schemas']['CustomShocksDTO'];
export type StressTestRequest = components['schemas']['StressTestRequest'];
export type StressScenario = StressTestRequest['scenario'];
export type StressTestPositionDTO = components['schemas']['StressTestPositionDTO'];
export type StressTestResponse = components['schemas']['StressTestResponse'];

export type RebalanceRequest = components['schemas']['RebalanceRequest'];
export type RebalanceAllocationDTO = components['schemas']['RebalanceAllocationDTO'];
export type RebalanceResponse = components['schemas']['RebalanceResponse'];

export type CsvRowErrorDTO = components['schemas']['CsvRowErrorDTO'];
export type CsvPreviewTxDTO = components['schemas']['CsvPreviewTxDTO'];
export type CsvImportResponse = components['schemas']['CsvImportResponse'];
export type CsvBroker = CsvImportResponse['broker'];
