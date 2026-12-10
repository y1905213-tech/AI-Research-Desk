import { z } from "zod";

export const InstrumentSchema = z.object({
  instrument_id: z.string(),
  company_id: z.string(),
  symbol: z.string(),
  name: z.string(),
  exchange: z.string(),
  sector: z.string(),
  currency: z.string(),
  support_status: z.string(),
  latest_quote_at: z.string().nullable().optional(),
});
export type Instrument = z.infer<typeof InstrumentSchema>;

export const SearchResponseSchema = z.object({
  items: z.array(InstrumentSchema),
  data_as_of: z.string(),
  data_quality: z.string(),
});

export const PriceResponseSchema = z.object({
  symbol: z.string(),
  snapshots: z.array(z.object({
    snapshot_id: z.string().nullable().optional(),
    symbol: z.string(),
    price: z.number(),
    timestamp: z.string(),
    currency: z.string(),
    source_provider: z.string(),
    data_type: z.string(),
    freshness: z.string(),
    delay_seconds: z.number().nullable().optional(),
    volume: z.number().nullable().optional(),
    provider_ref: z.string().nullable().optional(),
    limitations: z.array(z.string()),
  })),
  data_as_of: z.string().nullable(),
  data_quality: z.string(),
  source_provider: z.string(),
});
export type PriceResponse = z.infer<typeof PriceResponseSchema>;

export const EvidencePassageSchema = z.object({
  passage_id: z.string(),
  locator: z.string(),
  text: z.string(),
  text_hash: z.string(),
  source_timestamp: z.string().nullable().optional(),
  extraction_metadata: z.record(z.string(), z.unknown()).optional(),
});
export type EvidencePassage = z.infer<typeof EvidencePassageSchema>;

export const SourceSchema = z.object({
  source_document_id: z.string(),
  source_type: z.string(),
  publisher: z.string(),
  provider: z.string(),
  title: z.string(),
  published_at: z.string().nullable(),
  retrieved_at: z.string(),
  content_hash: z.string(),
  trust_status: z.string(),
  credibility: z.record(z.string(), z.unknown()).optional(),
  freshness: z.string().optional(),
  url: z.string().nullable().optional(),
  passages: z.array(EvidencePassageSchema),
});
export type SourceDocument = z.infer<typeof SourceSchema>;

export const ResearchRunSchema = z.object({
  research_run_id: z.string(),
  stock_symbol: z.string(),
  benchmark: z.string(),
  horizon_days: z.number(),
  mode: z.string(),
  status: z.string(),
  status_message: z.string().nullable().optional(),
  requested_at: z.string(),
  started_at: z.string().nullable().optional(),
  completed_at: z.string().nullable().optional(),
  effective_data_cutoff: z.string().nullable().optional(),
  failure_code: z.string().nullable().optional(),
  retry_count: z.number(),
  report_available: z.boolean(),
});
export type ResearchRun = z.infer<typeof ResearchRunSchema>;

const ClaimSchema = z.object({
  claim_id: z.string(),
  claim_type: z.string(),
  claim_text: z.string(),
  support_status: z.string(),
  citation_ids: z.array(z.string()),
  evidence_ids: z.array(z.string()).optional(),
  confidence: z.number().nullable().optional(),
  source_date: z.string().nullable().optional(),
  verification_status: z.string().optional(),
});
export type Claim = z.infer<typeof ClaimSchema>;

export const ForecastSchema = z.object({
  forecast_id: z.string(),
  stock: z.object({ instrument_id: z.string(), symbol: z.string(), exchange: z.string() }),
  benchmark: z.object({ benchmark: z.string() }),
  probability: z.number(),
  target_event: z.string(),
  horizon_days: z.number(),
  created_at: z.string(),
  resolves_at: z.string(),
  resolution_status: z.string(),
  original_probability: z.number(),
  original_benchmark: z.string(),
  original_horizon_days: z.number(),
  original_target_event: z.string(),
  original_locked: z.boolean(),
  original_content_hash: z.string(),
  source_mode: z.string(),
  outcome: z.record(z.string(), z.unknown()).nullable().optional(),
});
export type Forecast = z.infer<typeof ForecastSchema>;

export const ReportSchema = z.object({
  research_run_id: z.string(),
  company: InstrumentSchema,
  summary: z.string(),
  data_quality: z.string(),
  limitations: z.array(z.string()),
  agents: z.array(z.record(z.string(), z.unknown())),
  debate: z.array(z.record(z.string(), z.unknown())).default([]),
  judge: z.record(z.string(), z.unknown()),
  claims: z.array(ClaimSchema),
  citations: z.array(SourceSchema),
  citation_receipts: z.array(z.record(z.string(), z.unknown())).default([]),
  structured_research: z.record(z.string(), z.unknown()).optional(),
  forecast: ForecastSchema.nullable().optional(),
});
export type ResearchReport = z.infer<typeof ReportSchema>;

export const PortfolioSchema = z.object({
  portfolio_id: z.string(),
  name: z.string(),
  simulation_label: z.string(),
  base_currency: z.string(),
  starting_cash: z.number(),
  cash: z.number(),
  nav: z.number(),
  positions: z.array(z.object({
    instrument_id: z.string(),
    symbol: z.string(),
    name: z.string(),
    sector: z.string(),
    quantity: z.number(),
    average_cost: z.number(),
    market_value: z.number(),
    weight: z.number(),
  })),
  as_of: z.string(),
});
export type Portfolio = z.infer<typeof PortfolioSchema>;

export const RiskSchema = z.object({
  allowed: z.boolean(),
  rule_id: z.string().nullable().optional(),
  observed_value: z.number().nullable().optional(),
  limit_value: z.number().nullable().optional(),
  unit: z.string().nullable().optional(),
  as_of: z.string(),
  message: z.string(),
  next_safe_action: z.string(),
  estimated_notional: z.number(),
  price_snapshot: z.number(),
});
export type RiskResult = z.infer<typeof RiskSchema>;

export const OrderSchema = z.object({
  order_id: z.string(),
  portfolio_id: z.string(),
  instrument_id: z.string(),
  side: z.string(),
  quantity: z.number(),
  status: z.string(),
  fill_price: z.number().nullable(),
  notional: z.number().nullable(),
  simulation_label: z.string(),
  risk: RiskSchema,
  created_at: z.string(),
});
export type SimulatedOrder = z.infer<typeof OrderSchema>;

export const ShockSchema = z.object({
  test_id: z.string(),
  scenario_type: z.string(),
  fixture_id: z.string(),
  data_cutoff: z.string(),
  status: z.string(),
  pass_status: z.boolean().nullable(),
  result: z.record(z.string(), z.unknown()).nullable(),
  created_at: z.string(),
});
export type ShockTest = z.infer<typeof ShockSchema>;

export const ForecastEvaluationSchema = z.object({
  resolved_count: z.number(),
  scored_count: z.number(),
  mean_brier_score: z.number().nullable(),
  mean_log_loss: z.number().nullable(),
  method: z.string(),
});
export type ForecastEvaluation = z.infer<typeof ForecastEvaluationSchema>;

export const ProviderHealthSchema = z.object({
  providers: z.array(z.object({
    name: z.string(),
    type: z.string(),
    mode: z.string(),
    status: z.string(),
    configured: z.boolean(),
    verified: z.boolean(),
    message: z.string(),
  })),
});
export type ProviderHealth = z.infer<typeof ProviderHealthSchema>;
