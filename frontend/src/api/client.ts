import { z } from "zod";
import {
  Forecast,
  ForecastSchema,
  Instrument,
  Portfolio,
  PortfolioSchema,
  PriceResponse,
  PriceResponseSchema,
  ResearchReport,
  ResearchRun,
  ResearchRunSchema,
  ReportSchema,
  RiskResult,
  RiskSchema,
  SearchResponseSchema,
  ShockSchema,
  ShockTest,
  SimulatedOrder,
  OrderSchema,
  SourceDocument,
  EvidencePassage,
  EvidencePassageSchema,
  SourceSchema,
} from "./types";

const baseUrl = (import.meta.env.VITE_API_BASE_URL ?? "/api/v1").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code = "API_ERROR") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, schema: z.ZodType<T>, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 15_000);
  try {
    const response = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
      signal: controller.signal,
    });
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const error = body as { error?: { code?: string; message?: string }; detail?: { code?: string; message?: string } | string } | null;
      const structured = error?.error ?? (typeof error?.detail === "object" ? error.detail : undefined);
      const detail = structured?.message ?? (typeof error?.detail === "string" ? error.detail : undefined);
      const code = structured?.code;
      throw new ApiError(detail || `Request failed with status ${response.status}`, response.status, code);
    }
    const parsed = schema.safeParse(body);
    if (!parsed.success) {
      throw new ApiError("The server returned an invalid response.", response.status, "INVALID_API_RESPONSE");
    }
    return parsed.data;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("The request timed out. Check that the backend is running.", 408, "REQUEST_TIMEOUT");
    }
    if (error instanceof TypeError) {
      throw new ApiError("The backend is unavailable. Start the FastAPI server and try again.", 0, "NETWORK_ERROR");
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

const instrumentSchema = z.object({
  instrument_id: z.string(), company_id: z.string(), symbol: z.string(), name: z.string(), exchange: z.string(), sector: z.string(), currency: z.string(), support_status: z.string(), latest_quote_at: z.string().nullable().optional(),
});
const instrumentListSchema = z.object({ items: z.array(instrumentSchema), data_as_of: z.string(), data_quality: z.string() });
const debateSchema = z.array(z.object({ message_id: z.string(), agent_role: z.string(), message_type: z.string(), sequence_no: z.number(), content: z.record(z.string(), z.unknown()), created_at: z.string() }));
const citationSchema = z.array(z.object({ citation_id: z.string(), claim_id: z.string(), source_document_id: z.string(), evidence_passage_id: z.string(), support_status: z.string(), verifier_version: z.string(), validation: z.record(z.string(), z.unknown()), source: SourceSchema.nullable().optional(), passage: EvidencePassageSchema.nullable().optional() }));

export const api = {
  searchCompanies: (query: string) => request(`/companies?q=${encodeURIComponent(query)}`, instrumentListSchema),
  getCompany: (id: string) => request(`/companies/${encodeURIComponent(id)}`, instrumentSchema),
  getPrices: (id: string) => request(`/market/${encodeURIComponent(id)}/history`, PriceResponseSchema),
  getLatestMarketData: (symbol: string) => request(`/market/${encodeURIComponent(symbol)}/latest`, PriceResponseSchema),
  getSources: (id: string) => request(`/companies/${encodeURIComponent(id)}/sources`, z.array(SourceSchema)),
  getEvidenceDocument: (id: string) => request(`/evidence/documents/${encodeURIComponent(id)}`, SourceSchema),
  getEvidencePassage: (id: string) => request(`/evidence/passages/${encodeURIComponent(id)}`, EvidencePassageSchema),
  getResearchEvidence: (id: string) => request(`/research/${encodeURIComponent(id)}/evidence`, z.array(EvidencePassageSchema)),
  createResearch: (input: { stock_symbol: string; benchmark: string; horizon_days: number; mode: "fixture"; research_config?: Record<string, unknown> }) => request("/research", ResearchRunSchema, { method: "POST", body: JSON.stringify(input) }),
  getResearch: (id: string) => request(`/research/${id}`, ResearchRunSchema),
  getResearchReport: (id: string) => request(`/research/${id}/report`, ReportSchema),
  getResearchDebate: (id: string) => request(`/research/${id}/debate`, debateSchema),
  getResearchCitations: (id: string) => request(`/research/${id}/citations`, citationSchema),
  getForecasts: () => request("/forecasts", z.array(ForecastSchema)),
  getForecastEvaluation: () => request("/forecasts/evaluation/summary", z.object({ resolved_count: z.number(), scored_count: z.number(), mean_brier_score: z.number().nullable(), mean_log_loss: z.number().nullable(), method: z.string() })),
  resolveForecast: (id: string, input: { outcome: "occurred" | "not_occurred" | "cancelled"; resolved_at: string; stock_observation?: Record<string, unknown>; benchmark_observation?: Record<string, unknown> }) => request(`/forecasts/${id}/resolve`, ForecastSchema, { method: "POST", body: JSON.stringify(input) }),
  getPortfolios: () => request("/portfolios", z.array(PortfolioSchema)),
  createPortfolio: (name: string, starting_cash_inr: number) => request("/portfolios", PortfolioSchema, { method: "POST", body: JSON.stringify({ name, starting_cash_inr }) }),
  getPortfolio: (id: string) => request(`/portfolios/${id}`, PortfolioSchema),
  previewOrder: (portfolioId: string, input: { instrument_id: string; side: "buy" | "sell"; quantity: number }) => request(`/portfolios/${portfolioId}/orders/preview`, RiskSchema, { method: "POST", body: JSON.stringify({ ...input, order_type: "market_simulated" }) }),
  createOrder: (portfolioId: string, input: { instrument_id: string; side: "buy" | "sell"; quantity: number }) => request(`/portfolios/${portfolioId}/orders`, OrderSchema, { method: "POST", body: JSON.stringify({ ...input, order_type: "market_simulated" }) }),
  createShockTest: (scenario_type: "real_shock" | "fake_shock" | "poisoned_document") => request("/shock-tests", ShockSchema, { method: "POST", body: JSON.stringify({ scenario_type }) }),
  getShockTest: (id: string) => request(`/shock-tests/${id}`, ShockSchema),
  getHealth: () => request("/health", z.object({ status: z.string(), service: z.string(), version: z.string(), fixture_mode: z.boolean() })),
};

export type { EvidencePassage, Forecast, Instrument, Portfolio, PriceResponse, ResearchReport, ResearchRun, RiskResult, SimulatedOrder, ShockTest, SourceDocument };
