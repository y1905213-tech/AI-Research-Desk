import { describe, expect, it, vi } from "vitest";
import { api } from "./client";

const instrument = {
  instrument_id: "nse:INFY",
  company_id: "fixture-company-infy",
  symbol: "INFY",
  name: "Infosys Ltd. (fixture)",
  exchange: "NSE",
  sector: "Information Technology",
  currency: "INR",
  support_status: "supported",
  latest_quote_at: "2026-12-09T12:00:00Z",
};

describe("centralized API client", () => {
  it("parses a valid company search response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ items: [instrument], data_as_of: instrument.latest_quote_at, data_quality: "fixture" }), { status: 200, headers: { "Content-Type": "application/json" } })));

    const result = await api.searchCompanies("INFY");

    expect(result.items[0].symbol).toBe("INFY");
    expect(result.data_quality).toBe("fixture");
  });

  it("rejects an invalid backend payload instead of returning unsafe data", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ items: [{ symbol: "BROKEN" }] }), { status: 200, headers: { "Content-Type": "application/json" } })));

    await expect(api.searchCompanies("BROKEN")).rejects.toMatchObject({ code: "INVALID_API_RESPONSE" });
  });

  it("surfaces the backend error envelope", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: "INVALID_SYMBOL", message: "Unsupported stock symbol." } }), { status: 422, headers: { "Content-Type": "application/json" } })));

    await expect(api.searchCompanies("UNKNOWN")).rejects.toMatchObject({ code: "INVALID_SYMBOL", message: "Unsupported stock symbol." });
  });

  it("parses normalized market snapshots with freshness and limitations", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      symbol: "INFY",
      snapshots: [{
        snapshot_id: "snapshot-1",
        symbol: "INFY",
        price: 1720,
        timestamp: "2026-12-09T12:00:00Z",
        currency: "INR",
        source_provider: "fixture-market-provider",
        data_type: "historical",
        freshness: "historical",
        delay_seconds: 0,
        volume: 1000,
        provider_ref: "fixture:INFY:2026-12-09",
        limitations: ["Synthetic fixture data; not live market data."],
      }],
      data_as_of: "2026-12-09T12:00:00Z",
      data_quality: "historical",
      source_provider: "fixture-market-provider",
    }), { status: 200, headers: { "Content-Type": "application/json" } })));

    const result = await api.getPrices("nse:INFY");

    expect(result.snapshots[0].freshness).toBe("historical");
    expect(result.snapshots[0].limitations[0]).toContain("Synthetic");
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(expect.stringContaining("/market/nse%3AINFY/history"), expect.any(Object));
  });

  it("retrieves an exact evidence passage through the centralized client", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({
      passage_id: "passage-1",
      locator: "paragraph 1",
      text: "Revenue grew 10%.",
      text_hash: "sha256:test",
      source_timestamp: "2026-12-01T12:00:00Z",
      extraction_metadata: { preserved_exact: true },
    }), { status: 200, headers: { "Content-Type": "application/json" } })));

    const result = await api.getEvidencePassage("passage-1");

    expect(result.text).toBe("Revenue grew 10%.");
    expect(result.extraction_metadata?.preserved_exact).toBe(true);
  });
});
