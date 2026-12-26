export interface SecForm4TransactionDTO {
  id: string;
  accession_number: string;
  transaction_index: number;
  symbol: string;
  cik: string;
  insider_name: string;
  insider_title: string | null;
  is_director: boolean;
  is_officer: boolean;
  is_amendment: boolean;
  is_derivative: boolean;
  transaction_code: string;
  transaction_date: string;
  filing_accepted_at: number;
  shares: string;
  price_per_share: string | null;
  total_value_usd: string | null;
  footnote_text: string | null;
  source_url: string;
}

export interface SecForm4ListResponse {
  transactions: SecForm4TransactionDTO[];
}

export interface SecClusterParticipantDTO {
  insider_name: string;
  insider_title: string | null;
  total_shares: string;
  total_value_usd: string;
  transaction_date: string;
  accession_number: string;
  source_url: string;
}

export interface SecInsiderClusterDTO {
  symbol: string;
  cik: string;
  window_start: string;
  window_end: string;
  unique_insiders_count: number;
  transaction_count: number;
  total_value_usd: string;
  latest_filing_accepted_at: number;
  participants: SecClusterParticipantDTO[];
}

export interface SecClusterListResponse {
  window_days: number;
  min_insiders: number;
  min_total_value_usd: string;
  clusters: SecInsiderClusterDTO[];
}
