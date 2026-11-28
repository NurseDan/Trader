import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { asArray, asRecord, request, stringValue, takeFragmentToken } from "./api";
import type { RecordValue, Snapshot } from "./api";

type Page = "Overview" | "Orders & ledger" | "Strategies" | "Research" | "Backtests" | "System";
const initialSessionToken = takeFragmentToken();
const pages: Page[] = ["Overview", "Orders & ledger", "Strategies", "Research", "Backtests", "System"];
const activeStatuses = new Set(["PREPARED", "RESERVED", "DISPATCH_PENDING", "DISPATCHING", "SUBMISSION_UNKNOWN", "ACKNOWLEDGED", "PARTIALLY_FILLED", "CANCEL_PENDING"]);
const relaxers = new Set(["replay_start", "resume_normal", "resume_strategies", "resume_reductions_only"]);
const money = (value: unknown) => value === null || value === undefined || !Number.isFinite(Number(value)) ? "Not available" : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(Number(value));
const pct = (value: unknown) => value === null || value === undefined || !Number.isFinite(Number(value)) ? "Not available" : `${(Number(value) * 100).toFixed(1)}%`;
const human = (value: unknown) => stringValue(value, "Unknown").replaceAll("_", " ").toLowerCase();
const time = (value: unknown) => !value ? "Not yet observed" : new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" }).format(new Date(String(value)));

function Icon({ name, size = 20 }: { name: string; size?: number }) {
  const paths: Record<string, ReactNode> = {
    grid: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
    orders: <><path d="M7 4h13M7 12h13M7 20h13" /><path d="m2 4 1 1 2-2m-3 9 1 1 2-2m-3 9 1 1 2-2" /></>,
    flow: <><path d="M4 20V4m0 11 6-7 5 4 5-8" /><path d="M16 4h4v4" /></>,
    research: <><circle cx="10.5" cy="10.5" r="7" /><path d="m16 16 5 5M7 11l2-3 2 5 3-5" /></>,
    chart: <><path d="M4 3v17h17M8 16v-4m5 4V6m5 10V9" /></>,
    system: <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8m-4-4v4M7 9h3m-3 4h7" /></>,
    play: <path d="m8 5 11 7-11 7z" />,
    pause: <><path d="M8 5v14M16 5v14" /></>,
    stop: <rect x="5" y="5" width="14" height="14" rx="2" />,
    arrow: <path d="M4 12h16m-6-6 6 6-6 6" />,
    shield: <><path d="m12 3 8 3v6c0 5-8 9-8 9s-8-4-8-9V6z" /><path d="m8 12 3 3 5-6" /></>,
    chevron: <path d="m9 5 7 7-7 7" />,
  };
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name] ?? paths.grid}</svg>;
}

function Tag({ children, tone = "neutral" }: { children: ReactNode; tone?: string }) { return <span className={`tag ${tone}`}>{children}</span>; }
function Empty({ title, children }: { title: string; children: ReactNode }) { return <div className="empty"><span className="empty-symbol"><Icon name="flow" size={26} /></span><h3>{title}</h3><p>{children}</p></div>; }
function Panel({ title, subtitle, action, children, className = "" }: { title: string; subtitle?: string; action?: ReactNode; children: ReactNode; className?: string }) { return <section className={`panel ${className}`}><div className="panel-head"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</div>{children}</section>; }

function EquityTrace({ points }: { points: { equity: number; at: string }[] }) {
  if (points.length < 2) return <Empty title="A trace begins with the replay">Observed equity will appear as the engine processes events. These are invented prices, not market returns.</Empty>;
  const values = points.map(p => p.equity), low = Math.min(...values), high = Math.max(...values), spread = Math.max(high - low, 1);
  const coords = points.map((p, i) => `${36 + i / (points.length - 1) * 684},${162 - (p.equity - low) / spread * 118}`);
  return <div className="equity-trace"><div className="chart-range"><span>{money(high)}</span><span>{money(low)}</span></div><svg viewBox="0 0 756 194" role="img" aria-label="Observed simulated equity in this browser session"><defs><linearGradient id="fill" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#7ac7ac" stopOpacity=".25" /><stop offset="100%" stopColor="#7ac7ac" stopOpacity="0" /></linearGradient></defs><path d="M36 44H720M36 103H720M36 162H720" stroke="#ffffff0d" strokeDasharray="3 5" /><path d={`M${coords.join(" L")} L720 178 L36 178Z`} fill="url(#fill)" /><path d={`M${coords.join(" L")}`} fill="none" stroke="#8ed6b8" strokeWidth="2.5" /></svg><div className="chart-foot"><span>{time(points[0].at)} CT</span><span>{time(points.at(-1)?.at)} CT</span></div></div>;
}

function Orders({ orders, onCancel, disabled }: { orders: RecordValue[]; onCancel: (id: string) => void; disabled: boolean }) {
  const [selected, setSelected] = useState<RecordValue | null>(null);
  const focusBefore = useRef<HTMLElement | null>(null);
  const inspect = (order: RecordValue) => { focusBefore.current = document.activeElement as HTMLElement; setSelected(order); };
  useEffect(() => {
    if (!selected) return;
    const keyboard = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelected(null);
      if (event.key === "Tab") {
        event.preventDefault();
        document.querySelector<HTMLButtonElement>(".detail-dialog button")?.focus();
      }
    };
    document.addEventListener("keydown", keyboard);
    return () => { document.removeEventListener("keydown", keyboard); if (focusBefore.current?.isConnected) focusBefore.current.focus(); };
  }, [selected]);
  if (!orders.length) return <Empty title="Every order will have a record">Replay through the 100-bar warmup to see strategy decisions, reservations, and subsequent fills.</Empty>;
  return <><div className="table-scroll"><table><caption className="sr-only">Actual simulation order records</caption><thead><tr><th>Instrument</th><th>Side / size</th><th>Limit</th><th>Filled</th><th>State</th><th>Action</th></tr></thead><tbody>{[...orders].reverse().map((order, index) => <tr key={stringValue(order.intent_id, String(index))}><td><button className="text-button symbol" onClick={() => inspect(order)}>{stringValue(order.symbol)}</button><small>{stringValue(order.strategy_id ?? order.strategy, "Strategy order")}</small></td><td><span className={order.side === "sell" ? "amber" : "mint"}>{human(order.side)}</span> {stringValue(order.qty)}</td><td>{money(order.limit_price)}</td><td>{stringValue(order.filled_qty, "0")} / {stringValue(order.qty)}</td><td><Tag tone={order.status === "FILLED" ? "mint" : String(order.status).includes("UNKNOWN") ? "amber" : "neutral"}>{human(order.status)}</Tag></td><td>{activeStatuses.has(String(order.status)) ? <button className="small-button" disabled={disabled || order.status === "CANCEL_PENDING"} onClick={() => onCancel(stringValue(order.intent_id))}>Request cancel</button> : <button className="text-button muted" onClick={() => inspect(order)}>Details</button>}</td></tr>)}</tbody></table></div>{selected && <div className="detail-overlay" role="presentation" onClick={() => setSelected(null)}><section className="detail-dialog" role="dialog" aria-modal="true" aria-labelledby="order-title" onClick={e => e.stopPropagation()}><div className="panel-head"><h2 id="order-title">{stringValue(selected.symbol)} order record</h2><button className="small-button" autoFocus onClick={() => setSelected(null)}>Close</button></div><p className="muted">An accepted or cancel-pending order is not a confirmed fill or cancellation.</p><pre>{JSON.stringify(selected, null, 2)}</pre></section></div>}</>;
}

export default function App() {
  const [page, setPage] = useState<Page>("Overview");
  const [state, setState] = useState<Snapshot | null>(null);
  const [token, setToken] = useState(initialSessionToken);
  const [tokenInput, setTokenInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad: boolean } | null>(null);
  const [pending, setPending] = useState("");
  const [lastReceived, setLastReceived] = useState(0);
  const [clock, setClock] = useState(Date.now());
  const [trace, setTrace] = useState<{ equity: number; at: string }[]>([]);
  const [research, setResearch] = useState<RecordValue>({});
  const [backtests, setBacktests] = useState<RecordValue>({});
  const serverId = useRef("");
  const lastVersion = useRef(-1);

  const acceptSnapshot = useCallback((next: Snapshot) => {
    if (serverId.current && serverId.current !== next.service.id) { setToken(""); setNotice({ text: "The service restarted. Open its new local session URL to unlock controls.", bad: false }); }
    serverId.current = stringValue(next.service.id);
    setState(next); setLastReceived(Date.now()); setError(null);
    if (next.state_version !== lastVersion.current && next.equity !== undefined && Number.isFinite(Number(next.equity))) {
      setTrace(values => [...values, { equity: Number(next.equity), at: next.now }].slice(-240));
      lastVersion.current = next.state_version;
    }
  }, []);

  useEffect(() => {
    let alive = true, timer: number;
    let counter = 0;
    const poll = async () => {
      try {
        const next = await request<Snapshot>("/api/snapshot");
        if (!alive) return;
        acceptSnapshot(next);
        if (counter++ % 4 === 0) {
          const [jobs, runs] = await Promise.all([request<RecordValue>("/api/research"), request<RecordValue>("/api/backtests")]);
          if (alive) { setResearch(jobs); setBacktests(runs); }
        }
      } catch (problem) { if (alive) setError(problem instanceof Error ? problem.message : "Connection unavailable"); }
      if (alive) timer = window.setTimeout(poll, 800);
    };
    void poll();
    const ticker = window.setInterval(() => setClock(Date.now()), 1000);
    return () => { alive = false; window.clearTimeout(timer); window.clearInterval(ticker); };
  }, [acceptSnapshot]);

  const stale = !!error || !lastReceived || clock - lastReceived > 5000;
  const locked = !token;
  const disabled = locked || !!pending || stale;
  const gate = state?.gate ?? {};
  const replay = state?.replay ?? {};
  const cash = state?.cash ?? {};
  const orders = state?.orders ?? [];
  const working = orders.filter(order => activeStatuses.has(String(order.status)));
  const limits = asRecord(state?.risk_limits ?? state?.limits);
  const progress = Number(replay.total) ? Math.min(100, Number(replay.cursor) / Number(replay.total) * 100) : 0;

  async function send(name: string, extra: RecordValue = {}) {
    if (!token) return;
    setPending(name); setNotice(null);
    try {
      const payload: RecordValue = { command_id: crypto.randomUUID(), ...extra };
      if (relaxers.has(name)) {
        const fresh = await request<Snapshot>("/api/snapshot"); acceptSnapshot(fresh);
        payload.expected_state_version = fresh.state_version;
      }
      const receipt = await request<RecordValue>("/api/commands", { method: "POST", headers: { "Content-Type": "application/json", "X-DQ-Control-Token": token }, body: JSON.stringify({ name, payload }) });
      const messages: Record<string, string> = { stop_new_orders: "New order dispatch is stopped. Already-working orders can still fill.", cancel_open_orders: "Cancellation requests recorded. Check each final order state.", cancel_order: "Cancellation requested. Resources remain reserved until its outcome is confirmed.", close_positions: "Closing intents requested. Holdings change only after confirmed fills.", resume_normal: "Normal simulation resumed within the existing risk limits.", resume_reductions_only: "Only verified reductions may be submitted. New entries remain blocked.", pause_strategies: "Strategy proposals paused. Working orders remain active.", resume_strategies: "Strategy proposals resumed. Order and loss gates still apply.", replay_start: "Replay is running in the local service. You can close this browser.", replay_pause: "Replay paused. Engine state remains saved.", replay_step: "Timeline events queued for the local engine." };
      setNotice({ text: receipt.accepted ? messages[name] ?? "Command accepted." : human(receipt.code ?? receipt.message), bad: !receipt.accepted });
      acceptSnapshot(await request<Snapshot>("/api/snapshot"));
    } catch (problem) { setNotice({ text: problem instanceof Error ? problem.message : "Command was not confirmed.", bad: true }); }
    finally { setPending(""); }
  }

  async function analyze(kind: "research" | "backtests", action: "start" | "cancel", jobId?: string) {
    if (!token) return;
    setPending(`${kind}:${action}`); setNotice(null);
    try {
      const payload: RecordValue = { command_id: crypto.randomUUID() };
      if (jobId) payload.job_id = jobId;
      const receipt = await request<RecordValue>(`/api/${kind}/commands`, { method: "POST", headers: { "Content-Type": "application/json", "X-DQ-Control-Token": token }, body: JSON.stringify({ action, payload }) });
      setNotice({ text: receipt.accepted ? action === "start" ? "Local job queued. Its recorded result will appear when the worker finishes." : "Cancellation requested. The job is pending until its worker confirms the outcome." : stringValue(receipt.message, human(receipt.code)), bad: !receipt.accepted });
      const updated = await request<RecordValue>(`/api/${kind}`);
      if (kind === "research") setResearch(updated); else setBacktests(updated);
    } catch (problem) { setNotice({ text: problem instanceof Error ? problem.message : "Job was not confirmed.", bad: true }); }
    finally { setPending(""); }
  }

  function jobs(items: RecordValue[], kind: "research" | "backtests") {
    return <div className="job-list">{items.map(job => <details key={stringValue(job.job_id)}><summary><strong>{kind === "research" ? human(job.job_type) : stringValue(job.name, "Local verification")}</strong><Tag tone={job.status === "SUCCEEDED" ? "mint" : job.status === "FAILED" || job.status === "INTERRUPTED" ? "amber" : "neutral"}>{human(job.status)}</Tag></summary><p className="subtle">Started {time(job.created_at)} CT · synthetic inputs · no external cost</p>{["QUEUED", "RUNNING"].includes(String(job.status)) && <button className="small-button" disabled={disabled} onClick={() => void analyze(kind, "cancel", stringValue(job.job_id))}>Cancel local job</button>}<pre>{JSON.stringify(job.result ?? job, null, 2)}</pre></details>)}</div>;
  }

  const controls = <div className="controls"><button className="button primary" disabled={disabled || Boolean(replay.complete) || Boolean(replay.running)} onClick={() => void send("replay_start")}><Icon name="play" size={17} />Run replay</button><button className="button" disabled={disabled || !replay.running} onClick={() => void send("replay_pause")}><Icon name="pause" size={17} />Pause replay</button><button className="button" disabled={disabled || Boolean(replay.complete)} onClick={() => void send("replay_step", { count: 100 })}>Advance 100 events <Icon name="arrow" size={17} /></button></div>;

  function operations() {
    return <Panel title="Operator controls" subtitle="Each action has a separate effect."><div className="operator-actions"><div><strong>Strategy proposals</strong><span>Pause decisions; retain working orders.</span><button className="button" disabled={disabled} onClick={() => void send(gate.paused_strategies ? "resume_strategies" : "pause_strategies")}>{gate.paused_strategies ? "Resume strategies" : "Pause strategies"}</button></div><div><strong>New order dispatch</strong><span>A persistent stop includes closing orders.</span><button className="button danger" disabled={locked} onClick={() => void send("stop_new_orders")}><Icon name="stop" size={16} />Stop new orders</button></div><div><strong>Working orders</strong><span>A cancellation request is not final.</span><button className="button" disabled={disabled || !working.length} onClick={() => void send("cancel_open_orders")}>Cancel open orders</button></div><div><strong>Confirmed positions</strong><span>Closing creates orders; fills come later.</span><button className="button" disabled={disabled || !Object.values(state?.positions ?? {}).some(q => q > 0)} onClick={() => void send("close_positions")}>Close positions</button></div></div>{(gate.operator_stop || gate.exposure_policy === "REDUCE_ONLY") && <div className="resume-strip"><p><strong>{gate.operator_stop ? "New-order stop is active." : "Reductions only."}</strong> Resume requires current readiness. Loss latches cannot be reset here.</p><div><button className="small-button" disabled={disabled} onClick={() => void send("resume_reductions_only")}>Resume reductions only</button><button className="small-button" disabled={disabled || Boolean(gate.entry_latched)} onClick={() => void send("resume_normal")}>Resume normal simulation</button></div></div>}</Panel>;
  }

  function overview() {
    const detailsRaw = state?.position_details;
    const positions: RecordValue[] = Array.isArray(detailsRaw) ? asArray(detailsRaw) : Object.entries(asRecord(detailsRaw)).map(([symbol, detail]) => ({ symbol, ...asRecord(detail) })).filter(detail => Number(asRecord(detail).qty) > 0);
    return <><div className="summary-grid"><article className="metric featured"><div className="eyebrow">Simulated equity <Icon name="chart" size={18} /></div><strong>{money(state?.equity)}</strong><span>Invented dataset · no real account funds</span></article><article className="metric"><div className="eyebrow">Settled cash</div><strong>{money(cash.settled)}</strong><span>Reserved: {money(cash.reserved)}</span></article><article className="metric"><div className="eyebrow">Potential gross exposure</div><strong>{money(state?.potential_gross_exposure)}</strong><span>Includes potentially executable buys</span></article><article className="metric"><div className="eyebrow">Working orders</div><strong>{working.length.toString().padStart(2, "0")}</strong><span>{orders.length} total order records</span></article></div><div className="overview-grid"><Panel title="Equity observations" subtitle="Synthetic replay · observations from this browser session" action={<Tag tone="mint">LOCAL SIMULATOR</Tag>}><EquityTrace points={trace} /></Panel><Panel title="Replay session" subtitle="The service owns the clock."><div className="replay-number">{Math.round(progress)}<span>%</span></div><div className="progress-track"><div style={{ width: `${progress}%` }} /></div><div className="key-values"><span>Timeline events</span><strong>{stringValue(replay.cursor, "0")} / {stringValue(replay.total, "0")}</strong><span>Five-minute bars</span><strong>{stringValue(state?.provenance.bar_count, "0")}</strong><span>Engine time</span><strong>{time(state?.now)} CT</strong><span>Replay</span><strong className="mint">{stale ? "Unconfirmed" : replay.complete ? "Complete" : replay.running ? "Running" : Number(replay.steps_remaining) > 0 ? "Stepping" : "Paused"}</strong></div><p className="subtle">The first 100 completed bars warm each strategy. Signals and fills occur at separate events.</p></Panel></div>{operations()}<Panel title="Confirmed positions" subtitle="Pending exits do not remove holdings." action={<Tag>{Object.values(state?.positions ?? {}).filter(q => q > 0).length} positions</Tag>}>{positions.length ? <div className="position-grid">{positions.map((p, i) => <article className="position" key={stringValue(p.symbol, String(i))}><div className="position-symbol">{stringValue(p.symbol).slice(0, 2)}</div><div><strong>{stringValue(p.symbol)}</strong><span>{stringValue(p.qty)} whole shares</span></div><div className="position-value"><strong>{money(p.market_value)}</strong><span>Avg. {money(p.average_price ?? p.avg_entry_price)}</span></div></article>)}</div> : <Empty title="No confirmed positions">The ledger will show holdings only after the simulator confirms a fill.</Empty>}</Panel><Panel title="Latest order activity" action={<button className="text-button mint" onClick={() => setPage("Orders & ledger")}>View all <Icon name="arrow" size={15} /></button>}><Orders orders={orders.slice(-5)} disabled={disabled} onCancel={id => void send("cancel_order", { intent_id: id })} /></Panel></>;
  }

  function content() {
    if (page === "Overview") return overview();
    if (page === "Orders & ledger") return <>{operations()}<Panel title="Order history" subtitle="Intent, working state, and confirmed fills remain distinct."><Orders orders={orders} disabled={disabled} onCancel={id => void send("cancel_order", { intent_id: id })} /></Panel><Panel title="Journal" subtitle="Actual engine records, newest first.">{asArray(state?.journal).length ? <div className="journal-list">{asArray(state?.journal).slice(-60).reverse().map((entry, index) => <details key={stringValue(entry.event_id ?? entry.id, String(index))}><summary><span className="journal-dot" />{stringValue(entry.kind ?? entry.type ?? entry.event_type, "Journal entry")}<span className="muted">{stringValue(entry.symbol ?? entry.currency, "USD")}</span></summary><pre>{JSON.stringify(entry, null, 2)}</pre></details>)}</div> : <Empty title="No journal entries yet">Confirmed execution and accounting events will appear here.</Empty>}</Panel></>;
    if (page === "Strategies") return <><div className="strategy-grid">{[{ id: "trend_breakout_v1", title: "Trend breakout", kind: "UPTREND", body: "A completed close above the prior 20-bar high, filtered by EMA20, EMA50 and ATR. Exits use the shared execution engine.", icon: "flow" }, { id: "filtered_mean_reversion_v1", title: "Filtered mean reversion", kind: "RANGE", body: "A z-score at or below -2 within a neutral regime. No short positions; exits retain the entry ATR and actual fill price.", icon: "chart" }].map(s => <Panel key={s.id} title={s.title} action={<Icon name={s.icon} size={24} />}><Tag tone="mint">{s.kind}</Tag><p className="strategy-description">{s.body}</p><div className="strategy-foot"><code>{s.id}</code><span>100-bar warmup</span></div></Panel>)}</div><Panel title="One portfolio. Shared limits." subtitle="Strategies propose targets; deterministic risk and order services control admission."><div className="limit-grid">{[["Instrument exposure", limits.max_position_fraction], ["Gross exposure", limits.max_gross_fraction], ["Order size", limits.max_order_fraction], ["Daily-loss entry latch", limits.daily_loss_fraction], ["Drawdown entry latch", limits.drawdown_fraction]].map(([label, value]) => <article key={String(label)}><span>{String(label)}</span><strong>{pct(value)}</strong></article>)}<article><span>Maximum positions</span><strong>{stringValue(limits.max_positions, "Not available")}</strong></article></div><p className="subtle">Limits govern admission. A working order or price gap can produce a larger loss; a threshold is not guaranteed protection.</p></Panel><Panel title="Strategy state"><pre>{JSON.stringify(state?.strategies ?? {}, null, 2)}</pre></Panel></>;
    if (page === "Research") return <><div className="callout"><Icon name="shield" size={27} /><div><h2>Evidence has no trading authority.</h2><p>Local research describes completed observations. It cannot submit orders, reveal credentials, or change active limits.</p></div><Tag>EXTERNAL MODELS OFF</Tag></div><Panel title="Research jobs" subtitle="Summarize only the synthetic bars already observed by this replay." action={<button className="button primary" disabled={disabled || asArray(research.jobs).some(job => ["QUEUED", "RUNNING", "CANCEL_PENDING"].includes(String(job.status)))} onClick={() => void analyze("research", "start")}>Summarize observed data</button>}>{asArray(research.jobs).length ? jobs(asArray(research.jobs), "research") : <Empty title="A bounded local research workspace">Advance the replay to make completed bars observable, then run a dataset summary. One worker, a 120-second deadline, and 20 jobs per day.</Empty>}</Panel><Panel title="Research boundaries"><div className="boundary-grid"><div><span className="boundary-icon mint">01</span><h3>Versioned inputs</h3><p>Availability time, dataset hash, feed and assumptions stay attached to a research result.</p></div><div><span className="boundary-icon mint">02</span><h3>Bounded work</h3><p>Predefined jobs use time and concurrency limits. They do not run generated code or external models.</p></div><div><span className="boundary-icon mint">03</span><h3>Independent controls</h3><p>Order gates and fill processing remain available when a research job is unavailable.</p></div></div></Panel></>;
    if (page === "Backtests") return <><Panel title="Reproducible experiments" subtitle="An isolated run uses the production strategy, risk, order, and accounting engine."><div className="experiment-identity"><div><span>Current dataset</span><code>{stringValue(state?.provenance.dataset_id, "Loading")}</code></div><div><span>Source</span><strong>Invented deterministic OHLCV</strong></div><div><span>Execution</span><strong>Separate local simulator</strong></div><div><span>Observation clock</span><strong>Completed five-minute bars</strong></div></div><p className="subtle">The fixed verification uses at most 180 bars per symbol from this run's seed, with both versioned strategies and unchanged default limits. It records exact costs, source and configuration hashes, and the full trial count. Synthetic results are not market evidence or a return forecast.</p></Panel><Panel title="Recorded backtests" action={<button className="button primary" disabled={disabled || asArray(backtests.runs).some(job => ["QUEUED", "RUNNING", "CANCEL_PENDING"].includes(String(job.status)))} onClick={() => void analyze("backtests", "start")}>Run isolated verification</button>}>{asArray(backtests.runs).length ? jobs(asArray(backtests.runs), "backtests") : <Empty title="No separate backtest report recorded">Start a bounded local verification to create an immutable experiment manifest and actual ledger result. Your active replay remains independent.</Empty>}</Panel><Panel title="Current replay">{controls}<div className="progress-track large"><div style={{ width: `${progress}%` }} /></div><p className="subtle">{stringValue(replay.cursor, "0")} of {stringValue(replay.total, "0")} timeline events processed. The engine persists its cursor independently of the browser.</p></Panel></>;
    return <><div className="system-top"><Panel title="Local service" action={<Tag tone={stale ? "amber" : "mint"}>{stale ? "UNCONFIRMED" : "CONNECTED"}</Tag>}><div className="key-values"><span>Execution</span><strong>{stringValue(state?.execution_mode)}</strong><span>Data</span><strong>{stringValue(state?.data_mode)}</strong><span>Broker connection</span><strong>Not connected</strong><span>External models</span><strong>Disabled</strong><span>Running platform</span><strong>{stringValue(state?.service.platform)}</strong><span>State version</span><strong>{stringValue(state?.state_version)}</strong><span>Uptime</span><strong>{Math.floor(Number(state?.service.uptime_seconds ?? 0))} seconds</strong><span>Last response</span><strong>{time(state?.service.observed_at)} CT</strong></div></Panel><Panel title="Risk and health gates"><pre>{JSON.stringify({ gate: state?.gate ?? {}, health: state?.health ?? {} }, null, 2)}</pre></Panel></div>{operations()}<Panel title="Service lifecycle"><div className="boundary-grid"><div><h3>Close the browser</h3><p>An explicitly started replay continues in the local service. Reopen this page to observe persisted state.</p></div><div><h3>Stop the process</h3><p>Graceful shutdown pauses replay and persists the new-order stop. Restart requires an explicit safe resume.</p></div><div><h3>Sleep or interruption</h3><p>The watchdog pauses replay and requires readiness. An old page never confirms current engine health.</p></div></div></Panel></>;
  }

  return <div className="workspace"><aside className="sidebar"><a className="brand" href="/" aria-label="Dobar Quant overview"><span className="brand-mark"><Icon name="flow" size={25} /></span><span>DOBAR<span className="brand-sub">QUANT</span></span></a><div className="workspace-label">LOCAL WORKSPACE</div><nav aria-label="Workspace sections">{pages.map((item, index) => <button className={page === item ? "nav-link selected" : "nav-link"} aria-current={page === item ? "page" : undefined} key={item} onClick={() => setPage(item)}><Icon name={["grid", "orders", "flow", "research", "chart", "system"][index]} /><span>{item}</span>{page === item && <span className="nav-indicator" />}</button>)}</nav><div className="sidebar-bottom"><div className="mode-card"><span className="status-dot mint-dot" /><div><strong>Simulation workspace</strong><p>No real-money route</p></div></div><div className="profile"><div className="avatar">DQ</div><div><strong>Local operator</strong><span>Simulation workspace</span></div><Tag>LOCAL</Tag></div></div></aside><div className="main-shell"><header className="topbar"><div className="breadcrumb">Workspace <Icon name="chevron" size={12} /><strong>{page}</strong></div><div className={`connection ${stale ? "disconnected" : ""}`}><span className={`status-dot ${stale ? "amber-dot" : "mint-dot"}`} />{stale ? "Engine connection unconfirmed" : "Local engine connected"}</div></header><main><div className="page-heading"><div><div className="eyebrow">DOBAR QUANT / YOUR LOCAL WORKSPACE</div><h1>{page === "Overview" ? "Portfolio overview" : page}</h1><p>{page === "Overview" ? "Follow the capital, the decisions, and what happens next." : "Inspect the engine's actual state and recorded evidence."}</p></div><div className="mode-tags"><Tag tone="mint">{state?.execution_mode ?? "CONNECTING"}</Tag><Tag tone="amber">{state?.data_mode ?? "DATA UNCONFIRMED"}</Tag></div></div>{locked && <div className="session-banner"><Icon name="shield" /><div><strong>Controls are locked for this browser session.</strong><p>Open the private local URL printed by the service, or paste its session token. Tokens are kept only in memory.</p></div><form onSubmit={event => { event.preventDefault(); if (tokenInput.length >= 32) { setToken(tokenInput); setTokenInput(""); } }}><label className="sr-only" htmlFor="session-token">Local session token</label><input id="session-token" type="password" value={tokenInput} onChange={e => setTokenInput(e.target.value)} placeholder="Local session token" autoComplete="off" /><button className="small-button" disabled={tokenInput.length < 32}>Unlock</button></form></div>}{stale && <div className="notice bad" role="status">{error ? `Connection unavailable: ${error}. Displayed values may be stale.` : "Connecting to the local engine. No account data is fabricated while waiting."}</div>}{notice && <div className={`notice ${notice.bad ? "bad" : ""}`} role="status">{notice.text}<button className="text-button" onClick={() => setNotice(null)} aria-label="Dismiss notification">×</button></div>}{state && <>{page === "Overview" && <div className="replay-toolbar"><div><span className={`status-dot ${replay.running && !stale ? "mint-dot" : "amber-dot"}`} /><strong>{stale ? "Replay state unconfirmed" : replay.running ? "Replay running" : replay.complete ? "Dataset complete" : "Replay paused"}</strong><span className="muted">{time(state.now)} CT · simulated clock</span></div>{controls}</div>}{content()}</>}</main><footer><span>SIMULATION RESULTS ONLY · No real market-performance claim</span><span>Local service · whole shares · no live route</span></footer></div></div>;
}
