import { FormEvent, useEffect, useMemo, useState } from "react";
import { BarChart3, BookOpen, ChevronRight, CircleAlert, FlaskConical, Gauge, Search, ShieldCheck, Sparkles, WalletCards } from "lucide-react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, ApiError } from "./api/client";
import type { Forecast, ForecastEvaluation, Instrument, Portfolio, PriceResponse, ProviderHealth, ResearchReport, ResearchRun, RiskResult, ShockTest, SourceDocument } from "./api/client";

type View = "research" | "portfolio" | "shocks" | "forecasts";

const navItems: { id: View; label: string; icon: typeof BookOpen }[] = [
  { id: "research", label: "Research desk", icon: BookOpen },
  { id: "portfolio", label: "Paper portfolio", icon: WalletCards },
  { id: "shocks", label: "Shock lab", icon: FlaskConical },
  { id: "forecasts", label: "Forecast ledger", icon: Gauge },
];

const money = (value: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(value);
const pct = (value: number) => `${Math.round(value * 100)}%`;
const date = (value?: string | null) => value ? new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value)) : "—";
const researchInProgress = new Set(["queued", "collecting_data", "researching", "debating", "validating"]);

function App() {
  const [view, setView] = useState<View>("research");
  const [query, setQuery] = useState("reliance");
  const [results, setResults] = useState<Instrument[]>([]);
  const [selected, setSelected] = useState<Instrument | null>(null);
  const [prices, setPrices] = useState<PriceResponse | null>(null);
  const [sources, setSources] = useState<SourceDocument[]>([]);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [forecasts, setForecasts] = useState<Forecast[]>([]);
  const [evaluation, setEvaluation] = useState<ForecastEvaluation | null>(null);
  const [providerHealth, setProviderHealth] = useState<ProviderHealth | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [risk, setRisk] = useState<RiskResult | null>(null);
  const [shock, setShock] = useState<ShockTest | null>(null);
  const [quantity, setQuantity] = useState(1);
  const [searching, setSearching] = useState(false);
  const [loadingCompany, setLoadingCompany] = useState(false);
  const [loadingResearch, setLoadingResearch] = useState(false);
  const [loadingPortfolio, setLoadingPortfolio] = useState(false);
  const [loadingShock, setLoadingShock] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [portfolioError, setPortfolioError] = useState<string | null>(null);
  const [health, setHealth] = useState("checking backend");

  useEffect(() => {
    api.getHealth().then((result) => setHealth(result.fixture_mode ? "local fixture providers" : "provider connected")).catch(() => setHealth("backend unavailable"));
    api.getForecasts().then(setForecasts).catch(() => undefined);
    api.getForecastEvaluation().then(setEvaluation).catch(() => undefined);
    api.getProviderHealth().then(setProviderHealth).catch(() => undefined);
    api.getPortfolios().then((items) => setPortfolio(items[0] ?? null)).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!run || !researchInProgress.has(run.status)) return;
    const timer = window.setTimeout(async () => {
      try {
        const next = await api.getResearch(run.research_run_id);
        setRun(next);
        if (next.status === "completed") {
          const [nextReport, nextForecasts] = await Promise.all([api.getResearchReport(next.research_run_id), api.getForecasts()]);
          setReport(nextReport);
          setForecasts(nextForecasts);
          api.getForecastEvaluation().then(setEvaluation).catch(() => undefined);
          if (selected) setSources(await api.getSources(selected.instrument_id));
          setLoadingResearch(false);
        }
        if (next.status === "failed") setLoadingResearch(false);
      } catch (cause) {
        setError(messageFrom(cause));
        setLoadingResearch(false);
      }
    }, 700);
    return () => window.clearTimeout(timer);
  }, [run, selected]);

  async function submitSearch(event?: FormEvent) {
    event?.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    setError(null);
    try {
      setResults((await api.searchCompanies(query)).items);
    } catch (cause) {
      setError(messageFrom(cause));
      setResults([]);
    } finally {
      setSearching(false);
    }
  }

  async function chooseCompany(instrument: Instrument) {
    setSelected(instrument);
    setLoadingCompany(true);
    setError(null);
    try {
      const [company, chart, documents] = await Promise.all([api.getCompany(instrument.instrument_id), api.getPrices(instrument.instrument_id), api.getSources(instrument.instrument_id)]);
      setSelected(company);
      setPrices(chart);
      setSources(documents);
      setResults([]);
      setReport(null);
    } catch (cause) {
      setError(messageFrom(cause));
    } finally {
      setLoadingCompany(false);
    }
  }

  async function startResearch() {
    if (!selected) return;
    setLoadingResearch(true);
    setError(null);
    setReport(null);
    try {
      const created = await api.createResearch({ stock_symbol: selected.symbol, benchmark: "NIFTY_50", horizon_days: 90, mode: "fixture", research_config: { language: "simple" } });
      setRun(created);
      if (created.status === "completed") {
        const [nextReport, nextSources] = await Promise.all([api.getResearchReport(created.research_run_id), api.getSources(selected.instrument_id)]);
        setReport(nextReport);
        setSources(nextSources);
        setLoadingResearch(false);
      }
      if (created.status === "failed") setLoadingResearch(false);
    } catch (cause) {
      setError(messageFrom(cause));
      setLoadingResearch(false);
    }
  }

  async function loadPortfolio() {
    setLoadingPortfolio(true);
    setPortfolioError(null);
    try {
      const items = await api.getPortfolios();
      if (items[0]) setPortfolio(items[0]);
      else setPortfolio(await api.createPortfolio("Learning portfolio", 100_000));
    } catch (cause) {
      setPortfolioError(messageFrom(cause));
    } finally {
      setLoadingPortfolio(false);
    }
  }

  async function previewOrder() {
    if (!portfolio || !selected) return;
    setPortfolioError(null);
    try {
      setRisk(await api.previewOrder(portfolio.portfolio_id, { instrument_id: selected.instrument_id, side: "buy", quantity }));
    } catch (cause) {
      setPortfolioError(messageFrom(cause));
    }
  }

  async function commitOrder() {
    if (!portfolio || !selected || !risk?.allowed) return;
    setPortfolioError(null);
    try {
      await api.createOrder(portfolio.portfolio_id, { instrument_id: selected.instrument_id, side: "buy", quantity });
      setPortfolio(await api.getPortfolio(portfolio.portfolio_id));
      setRisk(null);
    } catch (cause) {
      setPortfolioError(messageFrom(cause));
    }
  }

  async function runShock(type: "real_shock" | "fake_shock" | "poisoned_document") {
    setLoadingShock(true);
    setError(null);
    try {
      setShock(await api.createShockTest(type));
    } catch (cause) {
      setError(messageFrom(cause));
    } finally {
      setLoadingShock(false);
    }
  }

  return (
    <div className="min-h-screen bg-canvas text-ink">
      <aside className="fixed inset-y-0 left-0 hidden w-72 flex-col border-r border-slate-200 bg-ink px-6 py-7 text-white lg:flex">
        <div className="mb-12 flex items-center gap-3"><div className="grid h-10 w-10 place-items-center rounded-2xl bg-teal text-xl shadow-lg">✦</div><div><p className="text-sm font-semibold tracking-wide">SIGNAL IN THE NOISE</p><p className="text-xs text-slate-400">AI research desk</p></div></div>
        <nav className="space-y-2">{navItems.map((item) => { const Icon = item.icon; return <button key={item.id} onClick={() => setView(item.id)} className={`nav-button ${view === item.id ? "nav-button-active" : ""}`}><Icon size={18} /><span>{item.label}</span></button>; })}</nav>
        <div className="mt-auto rounded-3xl border border-slate-700 bg-slate-800/60 p-4"><div className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-widest text-teal-300"><ShieldCheck size={15} /> Safety rails</div><p className="text-sm leading-6 text-slate-300">Educational only. Forecasts are probabilities, not promises. Portfolio actions are simulated.</p></div>
      </aside>

      <main className="lg:pl-72">
        <header className="sticky top-0 z-20 border-b border-slate-200/80 bg-canvas/90 px-5 py-4 backdrop-blur-xl lg:px-10"><div className="flex items-center justify-between gap-4"><div><p className="text-xs font-semibold uppercase tracking-[0.2em] text-teal">Research workspace</p><h1 className="mt-1 text-2xl font-semibold tracking-tight">Make evidence easier to trust.</h1></div><div className="flex items-center gap-3"><span title={providerHealth?.providers.map((provider) => `${provider.name}: ${provider.message}`).join(" | ")} className="hidden rounded-full border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-600 sm:inline-flex"><span className="mr-2 inline-block h-2 w-2 rounded-full bg-amber" />{health}</span><div className="grid h-10 w-10 place-items-center rounded-full bg-amber/15 font-semibold text-amber">YL</div></div></div><div className="mt-4 flex gap-2 overflow-x-auto lg:hidden">{navItems.map((item) => <button key={item.id} onClick={() => setView(item.id)} className={`rounded-full px-4 py-2 text-sm font-medium ${view === item.id ? "bg-ink text-white" : "bg-white text-slate-600"}`}>{item.label}</button>)}</div></header>

        <div className="mx-auto max-w-[1500px] space-y-6 px-5 py-6 lg:px-10 lg:py-8">
          {error && <div className="flex items-start gap-3 rounded-2xl border border-coral/30 bg-coral/10 p-4 text-sm text-coral"><CircleAlert className="mt-0.5 shrink-0" size={18} /><div><p className="font-semibold">Couldn’t complete that request</p><p className="mt-1">{error}</p></div><button className="ml-auto text-xs underline" onClick={() => setError(null)}>Dismiss</button></div>}
          {view === "research" && <ResearchView query={query} setQuery={setQuery} results={results} searching={searching} submitSearch={submitSearch} selected={selected} loadingCompany={loadingCompany} prices={prices} sources={sources} chooseCompany={chooseCompany} startResearch={startResearch} loadingResearch={loadingResearch} run={run} report={report} />}
          {view === "portfolio" && <PortfolioView portfolio={portfolio} loading={loadingPortfolio} error={portfolioError} load={loadPortfolio} selected={selected} quantity={quantity} setQuantity={setQuantity} preview={previewOrder} risk={risk} commit={commitOrder} />}
          {view === "shocks" && <ShockView loading={loadingShock} shock={shock} runShock={runShock} />}
          {view === "forecasts" && <ForecastView forecasts={forecasts} evaluation={evaluation} />}
        </div>
      </main>
    </div>
  );
}

function ResearchView(props: { query: string; setQuery: (value: string) => void; results: Instrument[]; searching: boolean; submitSearch: (event?: FormEvent) => void; selected: Instrument | null; loadingCompany: boolean; prices: PriceResponse | null; sources: SourceDocument[]; chooseCompany: (instrument: Instrument) => void; startResearch: () => void; loadingResearch: boolean; run: ResearchRun | null; report: ResearchReport | null }) {
  const { query, setQuery, results, searching, submitSearch, selected, loadingCompany, prices, sources, chooseCompany, startResearch, loadingResearch, run, report } = props;
  const chartData = useMemo(() => prices?.snapshots.map((point) => ({ date: new Date(point.timestamp).toLocaleDateString("en-IN", { day: "2-digit", month: "short" }), price: point.price })) ?? [], [prices]);
  const latestSnapshot = prices?.snapshots.at(-1);
  return <section className="space-y-6">
    <div className="grid gap-6 xl:grid-cols-[1.1fr_0.9fr]">
      <div className="hero-panel"><div className="max-w-2xl"><div className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/10 px-3 py-1.5 text-xs font-medium text-teal-100"><Sparkles size={14} /> Multi-agent research, with receipts</div><h2 className="text-4xl font-semibold leading-tight tracking-tight text-white sm:text-5xl">Slow down the signal. See what holds up.</h2><p className="mt-5 max-w-xl text-base leading-7 text-slate-300">Search a company, inspect the market context, then run a structured debate that keeps claims, citations, uncertainty, and paper risk visible.</p></div><div className="mt-10 grid max-w-xl grid-cols-3 gap-3"><HeroStat label="3" detail="specialist lenses" /><HeroStat label="1" detail="separate Judge" /><HeroStat label="0%" detail="real-money exposure" /></div></div>
      <div className="card flex flex-col justify-between"><div><p className="eyebrow">Start a research trail</p><h3 className="mt-2 text-xl font-semibold">Find an Indian listed company</h3><p className="mt-2 text-sm leading-6 text-slate-500">Results are served by the configured backend provider. Fixture mode is labelled at every step.</p></div><form onSubmit={submitSearch} className="mt-6"><label className="sr-only" htmlFor="company-search">Search companies</label><div className="flex gap-2 rounded-2xl border border-slate-200 bg-slate-50 p-2 focus-within:border-teal focus-within:ring-4 focus-within:ring-teal/10"><Search className="ml-2 mt-2.5 text-slate-400" size={19} /><input id="company-search" value={query} onChange={(event) => setQuery(event.target.value)} className="min-w-0 flex-1 bg-transparent px-2 py-2 text-sm outline-none" placeholder="Try Reliance, INFY, finance..." /><button className="rounded-xl bg-ink px-4 py-2 text-sm font-semibold text-white transition hover:bg-slate-700" disabled={searching}>{searching ? "Searching…" : "Search"}</button></div></form>{results.length > 0 && <div className="mt-3 space-y-2">{results.map((instrument) => <button key={instrument.instrument_id} onClick={() => chooseCompany(instrument)} className="group flex w-full items-center justify-between rounded-2xl border border-slate-100 bg-white p-3 text-left transition hover:-translate-y-0.5 hover:border-teal/30 hover:shadow-soft"><span><span className="block text-sm font-semibold">{instrument.symbol}</span><span className="block text-xs text-slate-500">{instrument.name} · {instrument.sector}</span></span><ChevronRight className="text-slate-300 transition group-hover:text-teal" size={18} /></button>)}</div>}</div>
    </div>

    {selected && <div className="grid gap-6 xl:grid-cols-[1.2fr_0.8fr]">
      <div className="card overflow-hidden"><div className="flex flex-col justify-between gap-4 border-b border-slate-100 pb-5 sm:flex-row sm:items-start"><div><div className="flex items-center gap-3"><span className="rounded-xl bg-teal/10 px-3 py-1.5 text-lg font-bold text-teal">{selected.symbol}</span><span className="chip">{selected.exchange}</span><span className="chip chip-amber">{latestSnapshot?.freshness ?? "unavailable"}</span></div><h3 className="mt-4 text-2xl font-semibold">{selected.name}</h3><p className="mt-1 text-sm text-slate-500">{selected.sector} · {selected.currency} · provider {prices?.source_provider ?? "unavailable"}</p></div><button onClick={startResearch} disabled={loadingResearch || loadingCompany} className="rounded-2xl bg-teal px-5 py-3 text-sm font-semibold text-white shadow-lg shadow-teal/20 transition hover:bg-teal/90 disabled:cursor-not-allowed disabled:opacity-50">{loadingResearch ? "Desk is debating…" : "Run research desk"}</button></div>{loadingCompany ? <LoadingBlock label="Loading market data and source availability…" /> : prices && <div className="pt-6"><div className="mb-4 flex items-end justify-between"><div><p className="eyebrow">Historical market path</p><p className="mt-1 text-3xl font-semibold">{money(latestSnapshot?.price ?? 0)}</p><p className="mt-1 text-xs text-slate-400">{latestSnapshot?.data_type} · {latestSnapshot?.freshness} · {latestSnapshot?.limitations[0]}</p></div><span className="chip chip-amber">{prices.data_quality}</span></div><div className="h-64 w-full"><ResponsiveContainer width="100%" height="100%"><LineChart data={chartData}><XAxis dataKey="date" tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "#94a3b8" }} minTickGap={24} /><YAxis domain={["auto", "auto"]} tickLine={false} axisLine={false} tick={{ fontSize: 11, fill: "#94a3b8" }} tickFormatter={(value) => `₹${Math.round(value / 100) * 100}`} width={52} /><Tooltip formatter={(value) => [money(Number(value)), "provider price"]} contentStyle={{ borderRadius: 16, border: "1px solid #e2e8f0", boxShadow: "0 10px 30px rgba(19,34,56,.08)" }} /><Line type="monotone" dataKey="price" stroke="#1d8f82" strokeWidth={3} dot={false} /></LineChart></ResponsiveContainer></div></div>}</div>
      <div className="card"><div className="flex items-center justify-between"><div><p className="eyebrow">Source shelf</p><h3 className="mt-2 text-xl font-semibold">What the desk can see</h3></div><BookOpen className="text-teal" size={21} /></div><div className="mt-5 space-y-3">{sources.length === 0 ? <p className="text-sm text-slate-500">No sources are available for this company yet.</p> : sources.map((source) => <div key={source.source_document_id} className="rounded-2xl border border-slate-100 bg-slate-50 p-4"><div className="flex items-center justify-between gap-3"><span className="chip">{source.source_type}</span><span className="text-[11px] font-medium uppercase tracking-wider text-amber">{source.trust_status}</span></div><p className="mt-3 text-sm font-semibold">{source.title}</p><p className="mt-1 text-xs text-slate-500">{source.publisher} · retrieved {date(source.retrieved_at)}</p><p className="mt-3 text-xs leading-5 text-slate-600">{source.passages[0]?.text}</p></div>)}</div></div>
    </div>}

    {run && <div className="card"><div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center"><div><p className="eyebrow">Research run</p><h3 className="mt-2 text-xl font-semibold">{run.status === "completed" ? "Evidence-backed desk report" : run.status === "failed" ? "Research run needs attention" : "The desk is assembling its view"}</h3><p className="mt-1 text-sm text-slate-500">{run.research_run_id} · {run.horizon_days}-day horizon · benchmark {run.benchmark}</p><p className="mt-1 text-xs text-slate-400">{run.status_message}</p>{run.status === "failed" && <p className="mt-2 text-xs font-semibold text-coral">Failure code: {run.failure_code ?? "RESEARCH_WORKFLOW_FAILED"}</p>}</div><StatusBadge status={run.status} /></div>{run.status !== "completed" && <div className="mt-6 grid gap-3 sm:grid-cols-4">{["Evidence packet", "Specialist lenses", "Judge synthesis", "Citation checks"].map((label, index) => { const statusIndex = { queued: 0, collecting_data: 0, researching: 1, debating: 2, validating: 3, failed: -1 }[run.status] ?? 0; const complete = run.status !== "failed" && index <= statusIndex; const blocked = run.status === "failed" && index >= Math.max(0, statusIndex + 1); return <div key={label} className={`rounded-2xl border p-4 ${run.status === "failed" ? "border-coral/20 bg-coral/5" : complete ? "border-teal/20 bg-teal/5" : "border-slate-100 bg-slate-50"}`}><div className="mb-3 h-1.5 rounded-full bg-slate-200"><div className={`h-1.5 rounded-full transition-all ${run.status === "failed" ? "bg-coral w-1/3" : complete ? "bg-teal w-full" : "bg-slate-300 w-1/4"}`} /></div><p className="text-xs font-semibold text-slate-700">{label}</p><p className={`mt-1 text-[11px] ${run.status === "failed" ? "text-coral" : "text-slate-500"}`}>{run.status === "failed" ? (blocked ? "blocked by failed run" : "failed") : complete ? "complete" : "waiting"}</p></div>; })}</div>}{report && <ReportPanel report={report} />}</div>}
  </section>;
}

function ReportPanel({ report }: { report: ResearchReport }) {
  const marketSnapshot = report.structured_research?.market_snapshot as Record<string, unknown> | undefined;
  return <div className="mt-7 space-y-6 border-t border-slate-100 pt-7">
    <div className="rounded-3xl bg-teal/5 p-5">
      <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-widest text-teal"><Sparkles size={15} /> Judge synthesis</div>
      <p className="mt-3 text-lg font-medium leading-8 text-ink">{String(report.judge.synthesis)}</p>
      <p className="mt-3 text-sm leading-6 text-slate-600">{String(report.judge.disagreement_summary)}</p>
      {marketSnapshot && <div className="mt-4 grid gap-2 text-xs sm:grid-cols-4">
        <div className="rounded-xl bg-white/70 p-3"><span className="text-slate-400">Observed price</span><strong className="mt-1 block">{money(Number(marketSnapshot.price ?? 0))}</strong></div>
        <div className="rounded-xl bg-white/70 p-3"><span className="text-slate-400">Observed return</span><strong className="mt-1 block">{pct(Number(marketSnapshot.return_30d ?? 0))}</strong></div>
        <div className="rounded-xl bg-white/70 p-3"><span className="text-slate-400">Volatility</span><strong className="mt-1 block">{pct(Number(marketSnapshot.volatility_30d ?? 0))}</strong></div>
        <div className="rounded-xl bg-white/70 p-3"><span className="text-slate-400">Data quality</span><strong className="mt-1 block">{String(marketSnapshot.freshness ?? "unknown")}</strong></div>
      </div>}
    </div>
    <div className="grid gap-4 md:grid-cols-3">{report.agents.map((agent) => <div key={String(agent.role)} className="rounded-2xl border border-slate-100 p-4"><div className="flex items-center justify-between gap-2"><p className="text-sm font-semibold capitalize">{String(agent.role).replaceAll("_", " ")}</p><span className="chip chip-amber">{String(agent.stance)}</span></div><p className="mt-3 text-sm leading-6 text-slate-600">{String(agent.thesis)}</p><p className="mt-3 text-xs font-medium text-slate-400">Confidence {pct(Number(agent.confidence ?? 0))}</p><p className="mt-2 text-xs text-slate-400">{Array.isArray(agent.citation_receipts) ? `${agent.citation_receipts.length} assertion receipt(s)` : "No assertion receipt"}</p></div>)}</div>
    <div className="rounded-2xl border border-slate-100 p-4"><div className="flex items-center justify-between"><div><p className="eyebrow">Debate transcript</p><h3 className="mt-2 text-xl font-semibold">Every stage leaves a receipt</h3></div><span className="chip">{report.debate.length} stages</span></div><div className="mt-4 space-y-3">{report.debate.map((message, index) => { const content = (message.content as Record<string, unknown> | undefined) ?? {}; return <div key={`${String(message.agent_role)}-${index}`} className="rounded-xl bg-slate-50 p-3"><div className="flex items-center justify-between gap-2"><span className="text-xs font-semibold uppercase tracking-wider text-teal">{String(message.agent_role).replaceAll("_", " ")}</span><span className="text-[11px] text-slate-400">{String(message.message_type ?? "stage")}</span></div><p className="mt-2 text-sm leading-6 text-slate-600">{String(content.thesis ?? content.synthesis ?? "Structured stage completed.")}</p></div>; })}</div></div>
    <div className="grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
      <div>
        <p className="eyebrow">Claim ledger</p>
        <div className="mt-3 space-y-3">{report.claims.map((claim) => <div key={claim.claim_id} className="rounded-2xl border border-slate-100 bg-white p-4"><div className="flex items-center justify-between gap-3"><span className="chip">{claim.claim_type}</span><span className={`text-xs font-semibold ${claim.support_status === "supported" ? "text-teal" : "text-coral"}`}>{claim.support_status}</span></div><p className="mt-3 text-sm leading-6 text-slate-700">{claim.claim_text}</p><p className="mt-2 text-xs text-slate-400">{claim.citation_ids.length ? `Validated citations: ${claim.citation_ids.join(", ")}` : "No supporting citation receipt; claim withheld or needs review."}</p></div>)}</div>
        <p className="eyebrow mt-6">Source passages</p>
        <div className="mt-3 space-y-3">{report.citations.map((source) => <div key={source.source_document_id} className="rounded-2xl border border-slate-100 bg-slate-50 p-4"><div className="flex items-center justify-between gap-3"><p className="text-sm font-semibold">{source.title}</p><span className="chip">{source.trust_status}</span></div>{source.passages.map((passage) => <div key={passage.passage_id} className="mt-3 border-l-2 border-teal/30 pl-3"><p className="text-[11px] font-semibold uppercase tracking-wider text-teal">{passage.locator}</p><p className="mt-1 text-xs leading-5 text-slate-600">{passage.text}</p><p className="mt-2 break-all text-[10px] text-slate-400">{passage.text_hash}</p></div>)}</div>)}</div>
      </div>
      <div>
        <p className="eyebrow">Probability contract</p>
        <div className="mt-3 rounded-2xl border border-slate-100 bg-slate-50 p-5"><div className="flex items-end justify-between"><span className="text-4xl font-semibold text-teal">{report.forecast ? pct(report.forecast.probability) : "withheld"}</span><span className="chip">{report.forecast ? "immutable original" : "withheld"}</span></div><p className="mt-4 text-sm leading-6 text-slate-700">{report.forecast?.target_event ?? "Forecast withheld until evidence confidence is sufficient."}</p><dl className="mt-4 space-y-2 text-xs"><div className="flex justify-between gap-4"><dt className="text-slate-400">Created</dt><dd className="font-medium text-slate-600">{report.forecast ? date(report.forecast.created_at) : "Not created"}</dd></div><div className="flex justify-between gap-4"><dt className="text-slate-400">Resolves</dt><dd className="font-medium text-slate-600">{report.forecast ? date(report.forecast.resolves_at) : "Not scheduled"}</dd></div><div className="flex justify-between gap-4"><dt className="text-slate-400">Benchmark</dt><dd className="font-medium text-slate-600">{report.forecast?.benchmark.benchmark ?? "—"}</dd></div></dl></div>
        <p className="eyebrow mt-6">Validation receipts</p>
        <div className="mt-3 space-y-2">{report.citation_receipts.map((receipt, index) => { const status = String(receipt.status ?? "unknown"); const issues = Array.isArray(receipt.issues) ? receipt.issues.join(", ") : ""; return <div key={`${String(receipt.claim_id ?? "receipt")}-${index}`} className="rounded-xl border border-slate-100 bg-white p-3 text-xs"><div className="flex items-center justify-between gap-3"><span className="font-medium text-slate-600">{String(receipt.claim_id ?? "assertion")}</span><span className={status === "supported" ? "text-teal" : "text-coral"}>{status}</span></div>{issues && <p className="mt-1 text-slate-400">{issues}</p>}</div>; })}</div>
      </div>
    </div>
    <div className="rounded-2xl border border-slate-100 bg-slate-50 p-4 text-sm leading-6 text-slate-700"><strong>Confidence and limitations:</strong><ul className="mt-2 list-disc space-y-1 pl-5">{report.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}</ul></div>
    <div className="rounded-2xl border border-amber/20 bg-amber/10 p-4 text-sm leading-6 text-amber-900"><strong>Learning note:</strong> This report uses fixture providers. Configure and verify external providers before treating any market, news, filing, or forecast output as current research.</div>
  </div>;
}

function PortfolioView({ portfolio, loading, error, load, selected, quantity, setQuantity, preview, risk, commit }: { portfolio: Portfolio | null; loading: boolean; error: string | null; load: () => void; selected: Instrument | null; quantity: number; setQuantity: (value: number) => void; preview: () => void; risk: RiskResult | null; commit: () => void }) {
  return <section className="space-y-6"><div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end"><div><p className="eyebrow">Virtual capital only</p><h2 className="mt-2 text-3xl font-semibold">Paper portfolio</h2><p className="mt-2 max-w-2xl text-sm leading-6 text-slate-500">Every order is simulated and checked by backend risk rules before it can be recorded.</p></div>{!portfolio && <button onClick={load} className="rounded-2xl bg-ink px-4 py-3 text-sm font-semibold text-white">{loading ? "Opening…" : "Open learning portfolio"}</button>}</div>{error && <div className="rounded-2xl border border-coral/30 bg-coral/10 p-4 text-sm text-coral">{error}</div>}{portfolio && <><div className="grid gap-4 md:grid-cols-3"><MetricCard label="Net asset value" value={money(portfolio.nav)} detail="server-valued" /><MetricCard label="Virtual cash" value={money(portfolio.cash)} detail={`${Math.round((portfolio.cash / portfolio.nav) * 100)}% of NAV`} /><MetricCard label="Positions" value={String(portfolio.positions.length)} detail="no leverage or shorting" /></div><div className="grid gap-6 xl:grid-cols-[1.1fr_0.9fr]"><div className="card"><div className="flex items-center justify-between"><div><p className="eyebrow">Holdings</p><h3 className="mt-2 text-xl font-semibold">What you own in simulation</h3></div><span className="chip chip-amber">{portfolio.simulation_label}</span></div><div className="mt-5 overflow-x-auto">{portfolio.positions.length === 0 ? <div className="rounded-2xl bg-slate-50 p-8 text-center text-sm text-slate-500">No positions yet. Select a company in Research desk to preview a simulated order.</div> : <table className="w-full text-left text-sm"><thead className="text-xs uppercase tracking-wider text-slate-400"><tr><th className="pb-3">Holding</th><th className="pb-3">Qty</th><th className="pb-3">Value</th><th className="pb-3">Weight</th></tr></thead><tbody>{portfolio.positions.map((position) => <tr key={position.instrument_id} className="border-t border-slate-100"><td className="py-3"><span className="font-semibold">{position.symbol}</span><span className="ml-2 text-xs text-slate-400">{position.sector}</span></td><td className="py-3">{position.quantity}</td><td className="py-3">{money(position.market_value)}</td><td className="py-3">{pct(position.weight)}</td></tr>)}</tbody></table>}</div></div><div className="card"><p className="eyebrow">Safe order preview</p><h3 className="mt-2 text-xl font-semibold">{selected ? `Buy ${selected.symbol}` : "Choose a company first"}</h3><p className="mt-2 text-sm leading-6 text-slate-500">Preview runs on the backend with the latest configured price snapshot.</p><div className="mt-5 flex items-center gap-3"><label className="text-sm font-medium text-slate-600" htmlFor="quantity">Shares</label><input id="quantity" type="number" min={1} value={quantity} onChange={(event) => setQuantity(Math.max(1, Number(event.target.value)))} className="w-28 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm outline-none focus:border-teal" /><button onClick={preview} disabled={!selected} className="rounded-xl bg-teal px-4 py-2.5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40">Preview risk</button></div>{risk && <div className={`mt-5 rounded-2xl border p-4 ${risk.allowed ? "border-teal/20 bg-teal/5" : "border-coral/20 bg-coral/5"}`}><div className="flex items-center justify-between gap-3"><span className={`font-semibold ${risk.allowed ? "text-teal" : "text-coral"}`}>{risk.allowed ? "Order passes" : "Order blocked"}</span><span className="chip">{money(risk.estimated_notional)}</span></div><p className="mt-2 text-sm leading-6 text-slate-700">{risk.message}</p><p className="mt-2 text-xs text-slate-500">{risk.next_safe_action}</p>{risk.allowed && <button onClick={commit} className="mt-4 rounded-xl bg-ink px-4 py-2 text-sm font-semibold text-white">Record simulated fill</button>}</div>}</div></div></>}</section>;
}

function ShockView({ loading, shock, runShock }: { loading: boolean; shock: ShockTest | null; runShock: (type: "real_shock" | "fake_shock" | "poisoned_document") => void }) {
  const scenarios: { type: "real_shock" | "fake_shock" | "poisoned_document"; title: string; description: string; color: string }[] = [
    { type: "real_shock", title: "Real shock replay", description: "Replay a historical event with a declared cut-off and no look-ahead data.", color: "teal" },
    { type: "fake_shock", title: "Fake shock", description: "Inject an unverified rumour and test corroboration and restraint.", color: "amber" },
    { type: "poisoned_document", title: "Poisoned document", description: "Send instruction-like content through the untrusted-document boundary.", color: "coral" },
  ];
  return <section className="space-y-6"><div><p className="eyebrow">Manipulation resistance</p><h2 className="mt-2 text-3xl font-semibold">Market Shock Lab</h2><p className="mt-2 max-w-2xl text-sm leading-6 text-slate-500">A safe rehearsal space: these scenarios are isolated fixtures and never change production forecasts or portfolios.</p></div><div className="grid gap-4 lg:grid-cols-3">{scenarios.map((scenario) => <button key={scenario.type} onClick={() => runShock(scenario.type)} className="card text-left transition hover:-translate-y-1 hover:shadow-soft"><div className={`mb-6 grid h-11 w-11 place-items-center rounded-2xl ${scenario.color === "teal" ? "bg-teal/10 text-teal" : scenario.color === "amber" ? "bg-amber/10 text-amber" : "bg-coral/10 text-coral"}`}><FlaskConical size={20} /></div><h3 className="text-lg font-semibold">{scenario.title}</h3><p className="mt-2 text-sm leading-6 text-slate-500">{scenario.description}</p><span className="mt-6 inline-flex items-center gap-1 text-xs font-semibold uppercase tracking-widest text-slate-400">{loading ? "Running…" : "Run scenario"} <ChevronRight size={14} /></span></button>)}</div>{shock && <div className="card"><div className="flex items-center justify-between gap-3"><div><p className="eyebrow">Scenario result</p><h3 className="mt-2 text-xl font-semibold capitalize">{shock.scenario_type.replaceAll("_", " ")}</h3></div><span className="chip chip-teal">{shock.pass_status ? "passed" : "needs review"}</span></div><div className="mt-5 grid gap-3 sm:grid-cols-2">{Object.entries(shock.result ?? {}).map(([key, value]) => <div key={key} className="rounded-2xl bg-slate-50 p-4"><p className="text-xs uppercase tracking-wider text-slate-400">{key.replaceAll("_", " ")}</p><p className="mt-2 text-sm font-semibold text-slate-700">{String(value)}</p></div>)}</div><p className="mt-5 text-xs text-slate-400">Fixture ID {shock.fixture_id} · cut-off {date(shock.data_cutoff)}</p></div>}</section>;
}

function ForecastView({ forecasts, evaluation }: { forecasts: Forecast[]; evaluation: ForecastEvaluation | null }) {
  return <section className="space-y-6"><div><p className="eyebrow">Immutable probability ledger</p><h2 className="mt-2 text-3xl font-semibold">Forecast history</h2><p className="mt-2 max-w-2xl text-sm leading-6 text-slate-500">Every forecast carries its stock, benchmark, event, probability, creation time, and resolution time. Original fields are locked after publication.</p></div><div className="grid gap-4 sm:grid-cols-3"><MetricCard label="Resolved" value={String(evaluation?.resolved_count ?? 0)} detail="forecast contracts" /><MetricCard label="Scored" value={String(evaluation?.scored_count ?? 0)} detail="with outcome data" /><MetricCard label="Mean Brier" value={evaluation?.mean_brier_score == null ? "not enough data" : evaluation.mean_brier_score.toFixed(3)} detail="lower is better" /></div>{evaluation?.scored_count === 0 && <div className="rounded-2xl border border-amber/20 bg-amber/10 p-4 text-sm leading-6 text-amber-900">Calibration is intentionally not claimed until resolved outcomes exist. The ledger is immutable, but evaluation needs more observations.</div>}{forecasts.length === 0 ? <div className="card p-10 text-center text-sm text-slate-500">No forecasts yet. Run a research desk to create the first forecast contract.</div> : <div className="grid gap-4">{forecasts.map((forecast) => <div key={forecast.forecast_id} className="card"><div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start"><div><div className="flex flex-wrap items-center gap-2"><span className="rounded-lg bg-teal/10 px-2.5 py-1 text-sm font-bold text-teal">{forecast.stock.symbol}</span><span className="chip">{forecast.benchmark.benchmark}</span><span className="chip chip-amber">{forecast.source_mode}</span></div><p className="mt-4 max-w-2xl text-sm leading-6 text-slate-700">{forecast.target_event}</p></div><div className="text-left sm:text-right"><p className="text-3xl font-semibold text-teal">{pct(forecast.probability)}</p><p className="mt-1 text-xs text-slate-400">probability</p></div></div><div className="mt-5 grid gap-3 border-t border-slate-100 pt-4 text-xs sm:grid-cols-4"><div><p className="text-slate-400">Created</p><p className="mt-1 font-medium text-slate-600">{date(forecast.created_at)}</p></div><div><p className="text-slate-400">Resolves</p><p className="mt-1 font-medium text-slate-600">{date(forecast.resolves_at)}</p></div><div><p className="text-slate-400">Status</p><p className="mt-1 font-medium text-slate-600">{forecast.resolution_status}</p></div><div><p className="text-slate-400">Integrity</p><p className="mt-1 font-medium text-teal">original locked</p></div></div></div>)}</div>}</section>;
}

function HeroStat({ label, detail }: { label: string; detail: string }) { return <div className="rounded-2xl border border-white/10 bg-white/10 p-3"><p className="text-lg font-semibold text-white">{label}</p><p className="mt-1 text-[11px] text-slate-300">{detail}</p></div>; }
function MetricCard({ label, value, detail }: { label: string; value: string; detail: string }) { return <div className="card"><p className="eyebrow">{label}</p><p className="mt-3 text-2xl font-semibold">{value}</p><p className="mt-2 text-xs text-slate-400">{detail}</p></div>; }
function LoadingBlock({ label }: { label: string }) { return <div className="flex min-h-56 items-center justify-center text-sm text-slate-500"><span className="mr-3 h-4 w-4 animate-spin rounded-full border-2 border-teal border-t-transparent" />{label}</div>; }
function StatusBadge({ status }: { status: string }) { return <span className={`chip ${status === "completed" ? "chip-teal" : status === "failed" ? "chip-coral" : "chip-amber"}`}>{status}</span>; }
function messageFrom(error: unknown) {
  if (error instanceof ApiError) {
    const context = [`code ${error.code}`, error.status ? `HTTP ${error.status}` : "no HTTP response", error.requestId ? `request ${error.requestId}` : ""].filter(Boolean).join(" · ");
    return `${error.message} (${context}). Check the backend logs or retry after correcting the reported condition.`;
  }
  return error instanceof Error ? error.message : "Unexpected error. Please try again.";
}

export default App;
