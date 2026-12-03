export type Company = {vintage: string; ticker: string; company: string; as_of: string}
export type Evidence = {evidence_id: string; document_type: string; coordinates: string | null; available_at: string; content_hash: string}
export type Thesis = {version: number; as_of: string; status: string; core_claims: {claim_id: string; statement?: string; claim?: string; evidence_ids: string[]}[]; catalysts: string[]; risks: string[]; invalidation_conditions: string[]}
export type Review = {dossier_id: string; reviewer: string; note: string; operation_id: string; thesis: Thesis}
export type Comparison = {before: Thesis; after: Thesis; evidence_added: string[]; evidence_removed: string[]; status_unchanged_with_changed_evidence: boolean}
export type FinancialPeriod = {period_end: string; fiscal_year: number; lineage_by_line_item: Record<string, string[]>} & Record<'revenue' | 'operating_income' | 'net_income' | 'total_assets' | 'total_debt' | 'cash_from_operations' | 'capital_expenditure', string>
export type Scenario = 'bear' | 'base' | 'bull'
type Sensitivity = {discount_rate: number; terminal_growth: number; equity_value_per_share: string}
type Valuation = {value_per_share: string; discount_rate: number; terminal_growth: number; sensitivity: Sensitivity[]}
export type Dossier = {
  dossier_id: string; request: {ticker: string; company_name: string; as_of: string};
  release_status: string; abstained: boolean; abstain_reason: string | null; thesis: Thesis | null;
  scenario_valuation: {probability_weighted_value: string; market_price: string; probabilities: Record<Scenario, number>} | null;
  statements: {reported_periods: FinancialPeriod[]; adjusted_periods: FinancialPeriod[]} | null;
  dcf: Partial<Record<Scenario, Valuation>>; reverse_dcf: Record<string, unknown>; comparables: Record<string, unknown> | null;
  input_evidence: {records: Evidence[]} | null; known_gaps: string[];
  specialist_artifacts: {artifact_id: string; role: string; claims: unknown[]}[];
}
export type Paper = {
  fund: string; start: string; end: string; metrics: Record<string, number>; positions: Record<string, unknown>[];
  latest: Record<string, unknown>; activity: Record<string, unknown>[]; evidence: Record<string, unknown>[];
  series: {as_of: string; nav: number; benchmark_nav: number}[]; digest: string;
  attribution: {
    starting_nav: number; ending_nav: number; net_pnl: number; reconciliation_residual: number;
    contributions: {ticker: string; holding_pnl: number; execution_pnl: number; fees: number; net_pnl: number}[];
  };
}
export type DeskReport = {
  case_id: string; as_of: string; audit_status: string; dossier_hash: string;
  stages: {sequence: number; role: string; status: string; actual_model: string | null; audited_claim_ids: string[]}[];
  forecasts: {forecast_id: string; ticker: string; status: string; abstain_reason: string | null}[];
  claims: unknown[]; sources: Evidence[];
}

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch('/v1/' + path, options)
  } catch {
    throw new Error('Could not reach the terminal. Retry to recover the same approval.')
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'The request failed (' + response.status + ').')
  }
  return response.json() as Promise<T>
}
export const title = (value: string) => value.replaceAll('_', ' ').replace(/^[a-z]/, char => char.toUpperCase())
export const shortDate = (value: string) => value.slice(0, 10)
export const money = (value: string | number) => new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'}).format(Number(value))
export const percent = (value: number) => new Intl.NumberFormat('en-US', {style: 'percent', maximumFractionDigits: 2}).format(value)

type FilingObservation = {value: string; value_unit: string; start: string | null; end: string; source_ids: string[]; fiscal_quarter: 'FY' | 'Q1' | 'Q2' | 'Q3' | 'Q4'}
export type FilingSourceCell = {fact_id: string; label: string; value: string; unit: string; period_end: string; source_url: string; raw_content_hash: string}
export type ArchivedReview = {
  comparison: {
    as_of: string;
    changes: {metric: string; status: string; reason: string | null; previous: FilingObservation | null; current: FilingObservation | null; delta: string | null; delta_unit: string | null}[];
    observations?: {observation: FilingObservation}[];
    source_cells: FilingSourceCell[];
  };
  explanation: {status: string; claims: {text: string; evidence_ids: string[]}[]; withheld: {metric: string; reason: string}[]};
}

type FilingVintage = {
  accession: string; form: string; filed_at: string; accepted_at: string;
  available_at: string; raw_content_hash: string; source_url: string;
}

export type FilingRestatement = {
  previous_accession: string; current_accession: string; as_of: string;
  status: 'compared' | 'partial' | 'abstained'; reason: string | null;
  previous_vintage: FilingVintage | null; current_vintage: FilingVintage | null;
  linkage: {original_filing_date: string; period_end: string; note_text: string; source_url: string} | null;
  changes: {
    metric: string; status: 'compared' | 'abstained'; reason: string | null;
    previous: FilingSourceCell | null; current: FilingSourceCell | null;
    delta: string | null; delta_unit: string | null;
    reconciliation: {previous: FilingSourceCell; adjustment: FilingSourceCell; current: FilingSourceCell} | null;
  }[];
  source_cells: FilingSourceCell[];
}

export type ArchivedFiling = {
  accession: string; cik: string; ticker: string | null; form: string; period_end: string; available_at: string;
}

export function plainDecimal(value: string): string {
  const pieces = /^(-?)(\d+)(?:\.(\d+))?[eE]([+-]?\d+)$/.exec(value)
  if (!pieces) return value
  const [, sign, whole, fraction = '', exponent] = pieces
  const digits = whole + fraction
  const point = whole.length + Number(exponent)
  if (Math.abs(point) > 1000) return value
  if (point <= 0) return sign + '0.' + '0'.repeat(-point) + digits
  if (point >= digits.length) return sign + digits + '0'.repeat(point - digits.length)
  return sign + digits.slice(0, point) + '.' + digits.slice(point)
}
