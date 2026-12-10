import { test, expect } from "@playwright/test";

const instrument = {
  instrument_id: "nse:RELIANCE",
  company_id: "fixture-company-reliance",
  symbol: "RELIANCE",
  name: "Reliance Industries Ltd. (fixture)",
  exchange: "NSE",
  sector: "Energy",
  currency: "INR",
  support_status: "supported",
  latest_quote_at: "2026-12-09T12:00:00Z",
};

const prices = {
  symbol: "RELIANCE",
  snapshots: [{ snapshot_id: "snapshot-1", symbol: "RELIANCE", price: 2940, timestamp: "2026-12-09T12:00:00Z", currency: "INR", source_provider: "fixture-market-provider", data_type: "historical", freshness: "historical", delay_seconds: 0, volume: 1000, provider_ref: "fixture:RELIANCE:2026-12-09", limitations: ["Synthetic fixture data; not live market data."] }],
  data_as_of: "2026-12-09T12:00:00Z",
  data_quality: "fixture",
  source_provider: "fixture-market-provider",
};

test("completes the browser research workflow with explicit fixture labels", async ({ page }) => {
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    let body: unknown;
    if (path.endsWith("/health")) body = { status: "ok", service: "AI Research Desk API", version: "0.2.0", fixture_mode: true };
    else if (path.endsWith("/provider-health")) body = { providers: [{ name: "fixture-market-provider", type: "market", mode: "fixture", status: "available", configured: true, verified: false, message: "Synthetic local provider." }] };
    else if (path.endsWith("/forecasts")) body = [];
    else if (path.endsWith("/forecasts/evaluation/summary")) body = { resolved_count: 0, scored_count: 0, mean_brier_score: null, mean_log_loss: null, method: "Brier score" };
    else if (path.includes("/companies/") && path.endsWith("/sources")) body = [];
    else if (path.includes("/companies/") && !path.endsWith("/sources")) body = instrument;
    else if (path.endsWith("/companies")) body = { items: [instrument], data_as_of: "2026-12-09T12:00:00Z", data_quality: "fixture" };
    else if (path.includes("/market/") && path.endsWith("/history")) body = prices;
    else if (path.endsWith("/research")) body = { research_run_id: "run-1", stock_symbol: "RELIANCE", benchmark: "NIFTY_50", horizon_days: 90, mode: "fixture", status: "completed", status_message: "Completed", requested_at: "2026-12-09T12:00:00Z", started_at: "2026-12-09T12:00:00Z", completed_at: "2026-12-09T12:01:00Z", effective_data_cutoff: "2026-12-09T12:00:00Z", failure_code: null, retry_count: 0, report_available: true };
    else if (path.endsWith("/research/run-1/report")) body = { research_run_id: "run-1", company: instrument, summary: "Fixture report", data_quality: "fixture", limitations: ["Synthetic fixture data."], agents: [{ role: "bull", stance: "constructive", thesis: "Fixture thesis", confidence: 0.6, citation_receipts: [] }], debate: [], judge: { synthesis: "Fixture Judge", disagreement_summary: "Synthetic", withhold_forecast: true }, claims: [], citations: [], citation_receipts: [], structured_research: { market_snapshot: { price: 2940, freshness: "historical" } }, forecast: null };
    else body = {};
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByText("RELIANCE", { exact: true }).first()).toBeVisible();
  await page.getByText("RELIANCE", { exact: true }).first().click();
  await expect(page.getByRole("button", { name: "Run research desk" })).toBeVisible();
  await page.getByRole("button", { name: "Run research desk" }).click();
  await expect(page.getByText("Fixture Judge")).toBeVisible();
  await expect(page.getByText("local fixture providers")).toBeVisible();
});
