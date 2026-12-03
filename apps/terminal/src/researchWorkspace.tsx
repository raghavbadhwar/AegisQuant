import {useEffect, useMemo, useRef, useState} from 'react'
import type {FormEvent} from 'react'
import {money, percent, request, title} from './api'
import {Panel, Status, Table} from './components'
import {RunChart} from './runChart'

const defaultPrompt = 'Backtest AAPL, MSFT from 2024-01-01 to 2024-03-31 weekly'
const examples = [
  {label: 'Weekly backtest', prompt: defaultPrompt},
  {label: 'Doubled-cost backtest', prompt: defaultPrompt + ' with doubled costs'},
  {label: 'Company dossier', prompt: 'Research CMPD as of 2025-07-01'},
]
const draftKey = 'aegis-workspace-request'
const runRoute = 'workspace/runs'
const portfolioColor = '#5be0b9'
const benchmarkColor = '#aab8ff'
const symbols = ['AAPL', 'AMZN', 'GOOGL', 'MSFT', 'NVDA'] as const
const firstDate = '2023-01-02'
const lastDate = '2025-12-31'

type RunSpec = {
  tickers: string[]
  start: string
  end: string
  cadence: 'daily' | 'weekly' | 'monthly'
  cost_multiplier: 1 | 2
}
type DossierPlan = {kind: 'dossier'; vintage: string; ticker: string; company: string; as_of: string}
type Plan = {kind: 'backtest'; spec: RunSpec} | DossierPlan
const defaultSpec: RunSpec = {
  tickers: ['AAPL', 'MSFT'],
  start: '2024-01-01',
  end: '2024-03-31',
  cadence: 'weekly',
  cost_multiplier: 1,
}
type Draft = {
  mode: 'settings' | 'prompt'
  spec: RunSpec
  prompt: string
  operation_id: string
}
type Metrics = {
  total_return: number
  benchmark_return: number
  max_drawdown: number
  total_turnover: number
  total_cost: number
  cycles: number
}
type RunSummary = {
  run_id: string
  prompt: string
  created_at: string
  spec: RunSpec
  metrics: Metrics
  dataset_hash: string
  result_digest: string
}
type RunPoint = {
  decision_at: string
  marked_at: string
  portfolio_nav: number
  benchmark_nav: number
  cash: number
  drawdown: number
  benchmark_drawdown: number
}
type RunFill = {
  cycle_id: string
  decision_at: string
  fill: {fill_id: string; filled_at: string; ticker: string; side: string; quantity: number; price: number; fee: number; slippage: number}
}
type Run = {
  summary: RunSummary
  series: RunPoint[]
  fills: RunFill[]
  benchmark: string
  code_revision: string
  code_tree_hash: string
  environment_lock_hash: string
}
type RunComparison = {
  previous: RunSummary
  current: RunSummary
  deltas: Metrics | null
  comparison_note: string | null
}

const measures = [
  {key: 'total_return', label: 'Net return', format: percent},
  {key: 'benchmark_return', label: 'Benchmark return', format: percent},
  {key: 'max_drawdown', label: 'Maximum drawdown', format: percent},
  {key: 'total_turnover', label: 'Gross turnover', format: percent},
  {key: 'total_cost', label: 'Execution cost', format: money},
  {key: 'cycles', label: 'Decision cycles', format: String},
] as const

function restoreDraft(): Draft {
  const initial: Draft = {mode: 'settings', spec: defaultSpec, prompt: '', operation_id: crypto.randomUUID()}
  const saved = sessionStorage.getItem(draftKey)
  if (saved) {
    try {
      const value = JSON.parse(saved) as Partial<Draft>
      if (typeof value.prompt === 'string' && typeof value.operation_id === 'string') {
        return {
          mode: value.mode ?? (value.prompt ? 'prompt' : 'settings'),
          spec: value.spec ?? defaultSpec,
          prompt: value.prompt,
          operation_id: value.operation_id,
        }
      }
    } catch {
      sessionStorage.removeItem(draftKey)
    }
  }
  return initial
}

function requestBody(draft: Draft) {
  return draft.mode === 'prompt' ? {prompt: draft.prompt} : {spec: draft.spec}
}

function ReadyToRun({spec}: {spec?: RunSpec}) {
  return <section className="workbench-empty" aria-label="Run results">
    <div className="workbench-empty-copy">
      <h2>Portfolio and benchmark equity</h2>
      <p>Prepare a plan and run it to see the equity curve, simulated fills and a saved receipt.</p>
    </div>
    {spec && <div className="workbench-empty-context">
      <span>Benchmark <b>SPY</b></span>
      <span>Rebalance <b>{title(spec.cadence)}</b></span>
      <span>Costs <b>{spec.cost_multiplier}×</b></span>
    </div>}
  </section>
}

function SettingsForm({spec, disabled, onChange}: {
  spec: RunSpec; disabled: boolean; onChange: (patch: Partial<RunSpec>) => void;
}) {
  return <fieldset className="settings-fields" disabled={disabled}>
    <fieldset className="ticker-choices">
      <legend>Symbols</legend>
      <div>
        {symbols.map(ticker => <label key={ticker} className="ticker-choice">
          <input type="checkbox" checked={spec.tickers.includes(ticker)} onChange={event => onChange({
            tickers: event.target.checked
              ? [...spec.tickers, ticker].sort()
              : spec.tickers.filter(item => item !== ticker),
          })}/>
          <span>{ticker}</span>
        </label>)}
      </div>
    </fieldset>
    <div className="settings-pair">
      <label>Start date<input type="date" required min={firstDate} max={spec.end || lastDate}
        value={spec.start} onChange={event => onChange({start: event.target.value})}/></label>
      <label>End date<input type="date" required min={spec.start || firstDate} max={lastDate}
        value={spec.end} onChange={event => onChange({end: event.target.value})}/></label>
    </div>
    <div className="settings-pair">
      <label>Rebalance cadence<select value={spec.cadence}
        onChange={event => onChange({cadence: event.target.value as RunSpec['cadence']})}>
        <option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option>
      </select></label>
      <label>Execution costs<select value={spec.cost_multiplier}
        onChange={event => onChange({cost_multiplier: event.target.value === '2' ? 2 : 1})}>
        <option value="1">Base costs</option><option value="2">Doubled costs</option>
      </select></label>
    </div>
  </fieldset>
}

function SavedRuns({catalog, run, busy, onOpen}: {
  catalog: RunSummary[]; run: Run | null; busy: boolean; onOpen: (id: string) => void;
}) {
  const [query, setQuery] = useState('')
  const normalized = query.toLowerCase().trim()
  const runs = catalog.filter(item =>
    [runLabel(item), item.spec.start, item.spec.end, item.run_id].some(value => value.toLowerCase().includes(normalized))
  )
  return <Panel heading="Saved runs" action={<span className="run-count">{catalog.length}</span>}>
    {catalog.length > 0 && <label>Search saved runs
      <input type="search" value={query} onChange={event => setQuery(event.target.value)} placeholder="Symbol, date or run ID"/>
    </label>}
    {runs.length > 0 ? <ul className="run-history">
      {runs.map(item => <li key={item.run_id}>
        <button className="run-card" type="button" disabled={busy}
          aria-current={run?.summary.run_id === item.run_id ? 'true' : undefined}
          aria-label={'Open run ' + item.run_id + ' · ' + runLabel(item)}
          onClick={() => onOpen(item.run_id)}>
          <strong>{item.spec.tickers.join(', ')}</strong>
          <span>{percent(item.metrics.total_return)} net</span>
          <span>{title(item.spec.cadence)} · {item.spec.cost_multiplier}× costs</span>
          <code>{item.run_id.slice(0, 8)}</code>
          <span>{item.spec.start} to {item.spec.end}</span>
        </button>
      </li>)}
    </ul> : <p className="muted">{catalog.length ? 'No saved runs match your search.' : 'Completed paper runs will appear here.'}</p>}
  </Panel>
}

const runPath = (id: string) => runRoute + '/' + encodeURIComponent(id)
const runLabel = (run: RunSummary) => {
  const spec = run.spec
  return spec.tickers.join(', ') + ' · ' + title(spec.cadence) + ' · ' + spec.cost_multiplier + '× costs'
}
const comparisonLabel = (run: RunSummary) => {
  const {tickers, start, cost_multiplier: costs} = run.spec
  const universe = tickers.length > 2 ? tickers[0] + ' +' + (tickers.length - 1) : tickers.join(', ')
  return universe + ' · ' + start + ' · ' + costs + '× · ' + run.run_id.slice(0, 8)
}
const dateTime = (timestamp: string) => new Date(timestamp).toISOString().slice(0, 16).replace('T', ' ') + ' UTC'

function ExecutionPlan({plan, onExecute, onOpenDossier, running, disabled}: {
  plan: Plan; onExecute: () => void; onOpenDossier: (plan: DossierPlan) => void; running: boolean; disabled: boolean;
}) {
  if (plan.kind === 'dossier') {
    return <Panel heading="Research plan">
      <dl className="run-facts">
        <div><dt>Company</dt><dd>{plan.company} ({plan.ticker})</dd></div>
        <div><dt>Filing cutoff</dt><dd>{dateTime(plan.as_of)}</dd></div>
        <div><dt>Source</dt><dd>Frozen company dossier</dd></div>
      </dl>
      <button className="primary" disabled={disabled} onClick={() => onOpenDossier(plan)}>Open company dossier</button>
    </Panel>
  }
  const spec = plan.spec
  return <Panel heading="Execution plan" action={
    <button className="primary" disabled={disabled} onClick={onExecute}>
      {running ? 'Running paper backtest…' : 'Run paper backtest'}
    </button>
  }>
    <dl className="run-facts">
      <div><dt>Universe</dt><dd>{spec.tickers.join(', ')}</dd></div>
      <div><dt>Period</dt><dd>{spec.start} to {spec.end}</dd></div>
      <div><dt>Rebalance</dt><dd>{title(spec.cadence)}</dd></div>
      <div><dt>Execution costs</dt><dd>{spec.cost_multiplier}× fee and slippage</dd></div>
      <div><dt>Inputs</dt><dd>Synthetic US equity prices</dd></div>
      <div><dt>Engine</dt><dd>AegisQuant paper simulation</dd></div>
    </dl>
  </Panel>
}

function RunDetail({run, onReuse, disabled}: {run: Run; onReuse: (spec: RunSpec) => void; disabled: boolean}) {
  const [tab, setTab] = useState<'Equity' | 'Drawdown' | 'Fills' | 'Provenance'>('Equity')
  const {summary, series, fills} = run
  const equityCurves = useMemo(() => [
    {name: 'Portfolio', color: portfolioColor, points: series.map(point => ({at: point.marked_at, value: point.portfolio_nav}))},
    {name: 'Benchmark', color: benchmarkColor, points: series.map(point => ({at: point.marked_at, value: point.benchmark_nav}))},
  ], [series])
  const drawdownCurves = useMemo(() => [
    {name: 'Portfolio', color: portfolioColor, points: series.map(point => ({at: point.marked_at, value: point.drawdown}))},
    {name: 'Benchmark', color: benchmarkColor, points: series.map(point => ({at: point.marked_at, value: point.benchmark_drawdown}))},
  ], [series])
  return <Panel heading="Run detail" action={<div className="run-actions">
    <button disabled={disabled} onClick={() => onReuse(summary.spec)}>Use run settings</button>
    <a className="button" href={'/v1/' + runPath(summary.run_id) + '/receipt.json'}>Export run JSON</a>
  </div>}>
    <div className="run-heading">
      <strong>{runLabel(summary)}</strong>
      <span className="muted">{summary.spec.start} to {summary.spec.end} · Benchmark {run.benchmark}</span>
    </div>
    <div className="metrics">
      {measures.filter(item => ['total_return', 'benchmark_return', 'max_drawdown', 'total_cost'].includes(item.key)).map(item =>
        <div key={item.key}><span>{item.label}</span><strong>{item.format(summary.metrics[item.key])}</strong></div>
      )}
    </div>
    <div className="run-tabs" role="group" aria-label="Run detail view">
      {(['Equity', 'Drawdown', 'Fills', 'Provenance'] as const).map(name =>
        <button key={name} aria-pressed={tab === name} onClick={() => setTab(name)}>{name}</button>
      )}
    </div>
    {tab === 'Equity' && <>
      <RunChart label="Run equity chart" curves={equityCurves}/>
      <details>
        <summary>Equity observations</summary>
        <Table label="Equity observations" columns={['Marked at', 'Portfolio', 'Benchmark', 'Cash']}
          rows={series.map(point => [dateTime(point.marked_at), money(point.portfolio_nav), money(point.benchmark_nav), money(point.cash)])}/>
      </details>
    </>}
    {tab === 'Drawdown' && <>
      <RunChart label="Run drawdown chart" curves={drawdownCurves} unit="percent"/>
      <details>
        <summary>Drawdown observations</summary>
        <Table label="Drawdown observations" columns={['Marked at', 'Portfolio', 'Benchmark']}
          rows={series.map(point => [dateTime(point.marked_at), percent(point.drawdown), percent(point.benchmark_drawdown)])}/>
      </details>
    </>}
    {tab === 'Fills' && <>
      <a href={'/v1/' + runPath(summary.run_id) + '/fills.csv'}>Export fills CSV</a>
      {fills.length > 0 ? <Table label="Simulated fills" columns={['Decision', 'Filled', 'Ticker', 'Side', 'Quantity', 'Price', 'Fee', 'Slippage']}
        rows={fills.map(({decision_at, fill}) => [
          dateTime(decision_at), dateTime(fill.filled_at), fill.ticker, title(fill.side),
          fill.quantity, money(fill.price), money(fill.fee), money(fill.slippage),
        ])}/> : <p>There were no executed fills in this run.</p>}
    </>}
    {tab === 'Provenance' && <dl className="run-facts provenance-facts">
      <div><dt>Request</dt><dd>{summary.prompt}</dd></div>
      <div><dt>Run ID</dt><dd><code>{summary.run_id}</code></dd></div>
      <div><dt>Benchmark</dt><dd>{run.benchmark}</dd></div>
      <div><dt>Dataset</dt><dd>Synthetic US equity prices</dd></div>
      <div><dt>Dataset SHA-256</dt><dd><code>{summary.dataset_hash}</code></dd></div>
      <div><dt>Result SHA-256</dt><dd><code>{summary.result_digest}</code></dd></div>
      <div><dt>Code revision</dt><dd><code>{run.code_revision}</code></dd></div>
      <div><dt>Source tree SHA-256</dt><dd><code>{run.code_tree_hash}</code></dd></div>
      <div><dt>Environment lock SHA-256</dt><dd><code>{run.environment_lock_hash}</code></dd></div>
    </dl>}
  </Panel>
}

function CompareRuns({catalog}: {catalog: RunSummary[]}) {
  const [baseline, setBaseline] = useState('')
  const [candidate, setCandidate] = useState('')
  const [comparison, setComparison] = useState<RunComparison | null>(null)
  const [curves, setCurves] = useState<{previous: RunPoint[]; current: RunPoint[]} | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const previous = baseline || catalog.at(-1)?.run_id || ''
  const current = candidate || catalog[0]?.run_id || ''

  async function compare(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setComparison(null)
    setCurves(null)
    try {
      const query = new URLSearchParams({previous, current})
      const result = await request<RunComparison>('workspace/comparison?' + query)
      setComparison(result)
      if (result.deltas) {
        const [baselineRun, candidateRun] = await Promise.all([
          request<Run>(runPath(previous)), request<Run>(runPath(current)),
        ])
        setCurves({previous: baselineRun.series, current: candidateRun.series})
      }
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <Panel heading="Run comparison">
    <form className="toolbar" onSubmit={compare}>
      <label>Baseline run<select value={previous} disabled={busy} onChange={event => {
        setBaseline(event.target.value)
        setComparison(null)
        setCurves(null)
      }}>{catalog.map(item => <option key={item.run_id} value={item.run_id}>{comparisonLabel(item)}</option>)}</select></label>
      <label>Comparison run<select value={current} disabled={busy} onChange={event => {
        setCandidate(event.target.value)
        setComparison(null)
        setCurves(null)
      }}>{catalog.map(item => <option key={item.run_id} value={item.run_id}>{comparisonLabel(item)}</option>)}</select></label>
      <button type="submit" disabled={busy || previous === current}>Compare saved runs</button>
    </form>
    <Status error={error} text={busy ? 'Loading saved runs…' : undefined}/>
    {comparison && <>
      {comparison.comparison_note && <p className="source-note">{comparison.comparison_note}</p>}
      <Table label="Run comparison metrics" columns={['Measure', 'Baseline', 'Comparison', 'Change']}
        rows={measures.map(item => [
          item.label, item.format(comparison.previous.metrics[item.key]), item.format(comparison.current.metrics[item.key]),
          comparison.deltas ? item.format(comparison.deltas[item.key]) : '—',
        ])}/>
    </>}
    {curves && <RunChart label="Compared portfolio equity chart" curves={[
      {name: 'Baseline run', color: portfolioColor, points: curves.previous.map(point => ({at: point.marked_at, value: point.portfolio_nav}))},
      {name: 'Comparison run', color: benchmarkColor, points: curves.current.map(point => ({at: point.marked_at, value: point.portfolio_nav}))},
    ]}/>}
  </Panel>
}

export function ResearchWorkspace({onOpenDossier}: {onOpenDossier: (ticker: string, vintage: string) => void}) {
  const [draft, setDraft] = useState(restoreDraft)
  const [plan, setPlan] = useState<Plan | null>(null)
  const [run, setRun] = useState<Run | null>(null)
  const [catalog, setCatalog] = useState<RunSummary[]>([])
  const [busy, setBusy] = useState<'plan' | 'run' | 'open' | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const resultRef = useRef<HTMLDivElement>(null)
  const settingsRef = useRef<HTMLDivElement>(null)
  const focusRun = useRef(false)
  const focusSettings = useRef(false)

  useEffect(() => {
    if (run && focusRun.current) {
      focusRun.current = false
      resultRef.current?.focus()
    }
  }, [run])

  useEffect(() => {
    if (focusSettings.current) {
      focusSettings.current = false
      settingsRef.current?.focus()
    }
  }, [draft])

  function displayRun(result: Run, reveal: boolean) {
    focusRun.current = reveal
    setRun(result)
    const url = new URL(location.href)
    url.searchParams.set('run', result.summary.run_id)
    window.history.replaceState(null, '', url)
  }

  useEffect(() => {
    void request<RunSummary[]>(runRoute).then(setCatalog).catch(problem => setError(problem.message))
    const saved = new URLSearchParams(location.search).get('run')
    if (saved) void openRun(saved, false)
  }, [])

  function updateDraft(patch: Partial<Omit<Draft, 'operation_id'>>) {
    const next = {...draft, ...patch, operation_id: crypto.randomUUID()}
    setDraft(next)
    sessionStorage.setItem(draftKey, JSON.stringify(next))
    setPlan(null)
    setError('')
    setMessage('')
  }

  function reuseSettings(spec: RunSpec) {
    focusSettings.current = true
    updateDraft({mode: 'settings', spec})
    setMessage('Run settings copied.')
  }

  async function prepare(event: FormEvent) {
    event.preventDefault()
    setBusy('plan')
    setError('')
    setMessage('')
    setPlan(null)
    try {
      setPlan(await request<Plan>('workspace/plan', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(requestBody(draft)),
      }))
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(null)
    }
  }

  async function execute() {
    setBusy('run')
    setError('')
    setMessage('')
    try {
      const result = await request<Run>(runRoute, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...requestBody(draft), operation_id: draft.operation_id}),
      })
      displayRun(result, true)
      setPlan(null)
      setCatalog(existing => [result.summary, ...existing.filter(item => item.run_id !== result.summary.run_id)])
      setMessage('Paper run saved.')
    } catch (problem) {
      const reason = (problem as Error).message
      setError(reason.startsWith('Could not reach the terminal')
        ? 'Could not reach the terminal. Retry to recover the same paper run.'
        : reason)
    } finally {
      setBusy(null)
    }
  }

  async function openRun(id: string, reveal: boolean) {
    setBusy('open')
    setError('')
    setMessage('')
    try {
      displayRun(await request<Run>(runPath(id)), reveal)
      setMessage('Saved paper run opened.')
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const canPrepare = draft.mode === 'prompt'
    ? Boolean(draft.prompt.trim())
    : Boolean(draft.spec.tickers.length && draft.spec.start && draft.spec.end)
  const previewSpec = plan?.kind === 'backtest'
    ? plan.spec
    : draft.mode === 'settings' ? draft.spec : undefined

  return <div className={'research-workspace' + (run ? ' has-run' : '')}>
    <div className="stack workbench-results" ref={resultRef} tabIndex={-1}>
      {run
        ? <RunDetail key={run.summary.run_id} run={run} onReuse={reuseSettings} disabled={Boolean(busy)}/>
        : <ReadyToRun spec={previewSpec}/>}
      {catalog.length >= 2 && <CompareRuns catalog={catalog}/>}
    </div>
    <div className="stack workbench-settings" ref={settingsRef} tabIndex={-1}>
      <Panel heading={draft.mode === 'settings' ? 'Backtest settings' : 'Research request'} action={
        <button className="mode-select" type="button" disabled={Boolean(busy)}
          onClick={() => updateDraft({mode: draft.mode === 'settings' ? 'prompt' : 'settings'})}>
          {draft.mode === 'settings' ? 'Use a prompt' : 'Use backtest settings'}
        </button>
      }>
        <form onSubmit={prepare}>
          {draft.mode === 'settings'
            ? <SettingsForm spec={draft.spec} disabled={Boolean(busy)}
                onChange={patch => updateDraft({spec: {...draft.spec, ...patch}})}/>
            : <label>Research request
                <textarea value={draft.prompt} disabled={Boolean(busy)} onChange={event => updateDraft({prompt: event.target.value})}
                  placeholder={defaultPrompt} required maxLength={256} rows={3}/>
              </label>}
          <button className="primary" type="submit" disabled={Boolean(busy) || !canPrepare}>Prepare plan</button>
        </form>
        {draft.mode === 'prompt' && <div className="workspace-prompts" aria-label="Example requests">
          {examples.map(example => <button key={example.label} type="button" disabled={Boolean(busy)}
            onClick={() => updateDraft({prompt: example.prompt})}>{example.label}</button>)}
        </div>}
        <Status error={error} text={busy === 'plan' ? 'Preparing plan…' : busy === 'run' ? 'Running the paper simulation…' : busy === 'open' ? 'Opening saved run…' : message}/>
      </Panel>
      {plan && <ExecutionPlan plan={plan} onExecute={() => void execute()} running={busy === 'run'} disabled={Boolean(busy)}
        onOpenDossier={dossier => onOpenDossier(dossier.ticker, dossier.vintage)}/>}
    </div>
    <aside className="workspace-runs">
      <SavedRuns catalog={catalog} run={run} busy={Boolean(busy)} onOpen={id => void openRun(id, true)}/>
    </aside>
  </div>
}
