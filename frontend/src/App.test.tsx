import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./api/client", () => ({
  ApiError: class ApiError extends Error {},
  api: {
    getHealth: vi.fn().mockResolvedValue({ status: "ok", service: "test", version: "test", fixture_mode: true }),
    getForecasts: vi.fn().mockResolvedValue([]),
    getForecastEvaluation: vi.fn().mockResolvedValue({ resolved_count: 0, scored_count: 0, mean_brier_score: null, mean_log_loss: null, method: "test" }),
    getProviderHealth: vi.fn().mockResolvedValue({ providers: [] }),
    getPortfolios: vi.fn().mockResolvedValue([]),
  },
}));

describe("research desk application shell", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("renders the research workspace and safety navigation", async () => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);

    await act(async () => {
      root.render(<App />);
    });

    expect(document.body.textContent).toContain("Make evidence easier to trust.");
    expect(document.body.textContent).toContain("Shock lab");
    expect(document.body.textContent).toContain("Forecast ledger");
    root.unmount();
  });
});
