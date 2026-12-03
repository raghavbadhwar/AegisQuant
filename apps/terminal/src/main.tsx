import {useEffect, useRef, useState} from 'react'
import type {FormEvent} from 'react'
import {createRoot} from 'react-dom/client'
import type {ArchivedFiling, ArchivedReview, Company, Comparison, DeskReport, Dossier, FilingRestatement, FilingSourceCell, FinancialPeriod, Paper, Review, Scenario} from './api'
import {money, percent, plainDecimal, request, shortDate, title} from './api'
import {Details, Panel, Status, Table} from './components'
import {ResearchWorkspace} from './researchWorkspace'
import {FilingDesk} from './filingDesk'
import './terminal.css'

const views = ['Research workspace', 'Company research', 'Filing review', 'Strategy lab', 'Paper portfolio', 'Experiments'] as const
type View = typeof views[number]
const scenarios = ['bear', 'base', 'bull'] as const
const financialFields = ['revenue', 'operating_income', 'net_income', 'total_assets', 'total_debt', 'cash_from_operations', 'capital_expenditure'] as const
type Pending = {operation_id: string; reviewer: string; note: string}

function Statements({dossier}: {dossier: Dossier}) {
  const [basis, setBasis] = useState<'reported_periods' | 'adjusted_periods'>('reported_periods')
  const periods = dossier.statements?.[basis] ?? []
  const [sources, setSources] = useState<string[]>([])
  return <Panel heading="Financial statements" action={
    <label className="inline">Basis <select value={basis} onChange={event => setBasis(event.target.value as typeof basis)}>
      <option value="reported_periods">Reported</option><option value="adjusted_periods">Adjusted</option>
    </select></label>
  }>
    {periods.length ? <Table label="Financial statements" columns={['Line item · USD', ...periods.map(period => period.period_end)]}
      rows={financialFields.map(field => [title(field), ...periods.map((period: FinancialPeriod) => (
        <button className="cell" aria-label={title(field) + ' source, ' + period.period_end}
          onClick={() => setSources(period.lineage_by_line_item[field] ?? [])}>{money(period[field])}</button>
      ))])} /> : <p>Statements are unavailable for this dossier.</p>}
    {!!sources.length && <div className="source-note"><strong>Line-item source IDs</strong><ul>{sources.map(source => <li key={source}><code>{source}</code></li>)}</ul></div>}
  </Panel>
}

function ValuationPanel({dossier}: {dossier: Dossier}) {
  const [scenario, setScenario] = useState<Scenario>('base')
  const valuation = dossier.scenario_valuation
  const selected = dossier.dcf[scenario]
  const points = selected?.sensitivity ?? []
  const growthRates = [...new Set(points.map(point => point.terminal_growth))]
  const discountRates = [...new Set(points.map(point => point.discount_rate))]
  return <Panel heading="Valuation" action={<label className="inline">Sensitivity <select value={scenario} onChange={e => setScenario(e.target.value as Scenario)}>
    {scenarios.map(name => <option key={name} value={name}>{title(name)}</option>)}
  </select></label>}>
    {valuation ? <>
      <div className="metrics">{scenarios.map(name => <div key={name}><span>{title(name)} DCF</span>
        <strong>{money(dossier.dcf[name]!.value_per_share)}</strong><small>{percent(valuation.probabilities[name])} scenario weight</small>
      </div>)}<div><span>Weighted value</span><strong>{money(valuation.probability_weighted_value)}</strong><small>Fixture price {money(valuation.market_price)}</small></div></div>
      {selected && <Table label="Valuation sensitivity" columns={['Discount rate / Growth', ...growthRates.map(percent)]}
        rows={discountRates.map(rate => [percent(rate), ...growthRates.map(growth => {
          const point = points.find(item => item.discount_rate === rate && item.terminal_growth === growth)
          return point ? money(point.equity_value_per_share) : '—'
        })])}/>}
      <Details label="Reverse DCF and comparable companies" data={{reverse_dcf: dossier.reverse_dcf, comparables: dossier.comparables}} />
    </> : <p>{dossier.abstain_reason ?? 'Valuation is unavailable.'}</p>}
  </Panel>
}

function savedDraft(vintage: string): Pending {
  const value = localStorage.getItem('aegis-review-' + vintage)
  if (value) {
    try { return JSON.parse(value) as Pending } catch { localStorage.removeItem('aegis-review-' + vintage) }
  }
  return {operation_id: crypto.randomUUID(), reviewer: '', note: ''}
}

function ReviewDesk({company, dossier}: {company: Company; dossier: Dossier}) {
  const [draft, setDraft] = useState(() => savedDraft(company.vintage))
  const [history, setHistory] = useState<Review[]>([])
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [previous, setPrevious] = useState('')
  const [current, setCurrent] = useState('')
  const [comparison, setComparison] = useState<Comparison | null>(null)
  const resource = 'reviews/' + encodeURIComponent(company.ticker)
  const cutoff = '?as_of=' + encodeURIComponent(company.as_of)
  const load = () => request<Review[]>(resource + cutoff).then(records => {
    setHistory(records)
    setPrevious(String(records.at(-2)?.thesis.version ?? ''))
    setCurrent(String(records.at(-1)?.thesis.version ?? ''))
  })
  useEffect(() => { void load().catch(problem => setError(problem.message)) }, [resource, cutoff])
  const alreadySaved = history.some(review => review.dossier_id === dossier.dossier_id)
  function edit(field: 'reviewer' | 'note', value: string) {
    const updated = {...draft, [field]: value, operation_id: crypto.randomUUID()}
    setDraft(updated)
    localStorage.setItem('aegis-review-' + company.vintage, JSON.stringify(updated))
  }
  async function approve(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setMessage('')
    setError('')
    localStorage.setItem('aegis-review-' + company.vintage, JSON.stringify(draft))
    try {
      await request<Review>('approvals', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...draft, vintage: company.vintage})})
      await load()
      localStorage.removeItem('aegis-review-' + company.vintage)
      setMessage('Revision saved.')
    } catch (problem) {
      setError((problem as Error).message)
    } finally {
      setBusy(false)
    }
  }
  async function compare() {
    setError('')
    setComparison(null)
    try {
      setComparison(await request<Comparison>(resource + '/comparison' + cutoff + '&previous=' + previous + '&current=' + current))
    } catch (problem) { setError((problem as Error).message) }
  }
  return <>
    <Panel heading="Analyst approval">
      <p className="muted">Filing cutoff {shortDate(company.as_of)} · {title(dossier.release_status)}</p>
      {dossier.abstained ? <p>{dossier.abstain_reason}</p> : alreadySaved ? <p>This filing vintage has an approved revision.</p> :
        <form onSubmit={approve}>
          <label>Reviewer<input required maxLength={160} value={draft.reviewer} onChange={e => edit('reviewer', e.target.value)} autoComplete="name"/></label>
          <label>Rationale<textarea maxLength={4000} value={draft.note} onChange={e => edit('note', e.target.value)} rows={3}/></label>
          <button className="primary" disabled={busy} type="submit">{busy ? 'Saving…' : 'Approve revision'}</button>
        </form>}
      <Status text={message} error={error}/>
    </Panel>
    <Panel heading="Thesis history">
      {history.length ? <Table label="Thesis history" columns={['Revision', 'Filing cutoff', 'Reviewer', 'Status', 'Rationale']}
        rows={history.map(review => [review.thesis.version, shortDate(review.thesis.as_of), review.reviewer, title(review.thesis.status), review.note || '—'])}
      /> : <p>No approved revisions at this cutoff.</p>}
      {history.length > 1 && <div className="toolbar">
        <label>Previous revision<select value={previous} onChange={e => setPrevious(e.target.value)}>{history.map(({thesis}) => <option key={thesis.version} value={thesis.version}>{thesis.version}</option>)}</select></label>
        <label>Current revision<select value={current} onChange={e => setCurrent(e.target.value)}>{history.map(({thesis}) => <option key={thesis.version} value={thesis.version}>{thesis.version}</option>)}</select></label>
        <button onClick={compare} disabled={Number(previous) >= Number(current)}>Compare revisions</button>
      </div>}
      {comparison && <div className="comparison"><h3>Evidence changes</h3>
        <p>{title(comparison.before.status)} → {title(comparison.after.status)}{comparison.status_unchanged_with_changed_evidence && ' · Evidence changed'}</p>
        <div className="split">{([['Added evidence', comparison.evidence_added], ['Removed evidence', comparison.evidence_removed]] as const).map(([label, ids]) =>
          <div key={label}><h4>{label}</h4>{ids.length ? <ul>{ids.map(id => <li key={id}><code>{id}</code></li>)}</ul> : <p>None</p>}</div>)}</div>
      </div>}
    </Panel>
  </>
}

function EvidencePanel({dossier}: {dossier: Dossier}) {
  const records = dossier.input_evidence?.records ?? []
  return <Panel heading="Filing evidence">
    {records.length ? <Table label="Filing evidence" columns={['Source ID', 'Document', 'Available', 'Source cell']}
      rows={records.map(row => [<code>{row.evidence_id}</code>, title(row.document_type), shortDate(row.available_at), row.coordinates ?? '—'])}
    /> : <p>No filing evidence for this dossier.</p>}
    <Details label="Evidence digests" data={records.map(row => ({source: row.evidence_id, sha256: row.content_hash}))}/>
  </Panel>
}

function filingChangesLabel(comparison: ArchivedReview['comparison']): string {
  const observations = [
    ...(comparison.observations ?? []).map(item => item.observation),
    ...comparison.changes.flatMap(item => [item.previous, item.current]),
  ]
  const annual = observations.some(item => item?.fiscal_quarter === 'FY')
  const quarterly = observations.some(item => item?.fiscal_quarter && item.fiscal_quarter !== 'FY')
  const mixed = comparison.changes.some(item => item.reason === 'mixed_fiscal_period_basis')
  if (mixed || annual === quarterly) return 'Filing changes'
  return annual ? 'Annual filing changes' : 'Quarterly filing changes'
}

function RestatementReview({result}: {result: FilingRestatement}) {
  const sourceValue = (cell: FilingSourceCell | null) => cell
    ? <a href={cell.source_url} target="_blank" rel="noopener noreferrer">{plainDecimal(cell.value)} {cell.unit}</a>
    : 'Unavailable'
  const hasMetricDetails = result.changes.some(change => change.delta !== null || change.reason !== result.reason)
  return <section aria-label="Restatement review">
    {result.reason && <p role="status">{title(result.reason)}</p>}
    {result.previous_vintage && result.current_vintage && <Table label="Filing vintages"
      columns={['Filing', 'Accession', 'Accepted', 'Available']}
      rows={[result.previous_vintage, result.current_vintage].map(vintage => [
        vintage.form,
        <a href={vintage.source_url} target="_blank" rel="noopener noreferrer">{vintage.accession}</a>,
        vintage.accepted_at,
        vintage.available_at,
      ])}/>}
    {result.linkage && <details className="source-note">
      <summary>Amendment linkage</summary>
      <p>{result.linkage.note_text}</p>
      <a href={result.linkage.source_url} target="_blank" rel="noopener noreferrer">Open explanatory note</a>
    </details>}
    {hasMetricDetails && <Table label="Same-period filing corrections"
      columns={['Metric', 'As originally reported', 'As restated', 'Change', 'Note adjustment']}
      rows={result.changes.map(change => [
        title(change.metric), sourceValue(change.previous), sourceValue(change.current),
        change.delta === null ? title(change.reason ?? change.status) : plainDecimal(change.delta) + ' ' + (change.delta_unit ?? ''),
        sourceValue(change.reconciliation?.adjustment ?? null),
      ])}/>}
    {result.source_cells.length > 0 && <Table label="Verified restatement cells"
      columns={['Source cell', 'Value', 'Period end']}
      rows={result.source_cells.map(cell => [
        <a href={cell.source_url} target="_blank" rel="noopener noreferrer">{cell.label}</a>,
        plainDecimal(cell.value) + ' ' + cell.unit, cell.period_end,
      ])}/>}
  </section>
}

function ArchivedFilings() {
  const [previous, setPrevious] = useState('')
  const [current, setCurrent] = useState('')
  const [cutoff, setCutoff] = useState('')
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<ArchivedReview | null>(null)
  const [restatement, setRestatement] = useState<FilingRestatement | null>(null)
  const [catalog, setCatalog] = useState<ArchivedFiling[] | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState<'comparison' | 'restatement' | null>(null)
  const active = useRef<AbortController | null>(null)
  useEffect(() => () => active.current?.abort(), [])
  async function compare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (active.current) return
    const {submitter} = event.nativeEvent as SubmitEvent
    const mode = submitter instanceof HTMLButtonElement && submitter.value === 'restatement'
      ? 'restatement' : 'comparison'
    const controller = new AbortController()
    active.current = controller
    setLoading(mode); setError(''); setResult(null); setRestatement(null); setQuery('')
    const search = new URLSearchParams({previous, current, as_of: cutoff}).toString()
    try {
      const options = {signal: controller.signal}
      if (mode === 'restatement') {
        setRestatement(await request<FilingRestatement>('filings/restatement?' + search, options))
      } else {
        setResult(await request<ArchivedReview>('filings/comparison?' + search, options))
      }
      setQuery(search)
    } catch (problem) {
      if (!controller.signal.aborted) setError((problem as Error).message)
    } finally {
      active.current = null
      setLoading(null)
    }
  }
  async function browseArchive() {
    setError('')
    try { setCatalog(await request<ArchivedFiling[]>('filings?as_of=' + encodeURIComponent(cutoff))) }
    catch (problem) { setError((problem as Error).message) }
  }
  const observation = (value: ArchivedReview['comparison']['changes'][number]['current']) =>
    value ? <>{plainDecimal(value.value)} {value.value_unit}<br/><small>{value.start ? value.start + ' – ' : ''}{value.end}</small></> : 'Unavailable'
  return <Panel heading="Archived SEC comparison" action={
    result ? <a className="button" href={'/v1/filings/comparison.csv?' + query}>Export CSV</a>
      : restatement && <a className="button" href={'/v1/filings/restatement?' + query} download="filing-restatement.json">Export restatement JSON</a>
  }>
    <p className="muted">Compare captured SEC filings by accession. Enter an ISO 8601 cutoff with timezone.</p>
    <form className="toolbar" onSubmit={compare}>
      <label>Previous accession<input required pattern="[0-9]{10}-[0-9]{2}-[0-9]{6}" value={previous} onChange={e => setPrevious(e.target.value)}/></label>
      <label>Current accession<input required pattern="[0-9]{10}-[0-9]{2}-[0-9]{6}" value={current} onChange={e => setCurrent(e.target.value)}/></label>
      <label>Evidence cutoff<input required placeholder="2025-07-01T20:00:00Z" value={cutoff} onChange={e => {setCutoff(e.target.value); setCatalog(null)}}/></label>
      <button type="submit" disabled={loading !== null}>{loading === 'comparison' ? 'Comparing…' : 'Compare filings'}</button>
      <button type="submit" value="restatement" disabled={loading !== null}>{loading === 'restatement' ? 'Reviewing…' : 'Review restatement'}</button>
      {loading === 'restatement' && <button type="button" onClick={() => active.current?.abort()}>Cancel restatement review</button>}
    </form>
    <button onClick={() => void browseArchive()} disabled={!cutoff}>Find archived filings</button>
    <Status error={error}/>
    {catalog && (catalog.length ? <Table label="Archived filings" columns={['Issuer', 'Accession', 'Form', 'Available', 'Select']}
      rows={catalog.map(filing => [filing.ticker ?? filing.cik, filing.accession, filing.form, shortDate(filing.available_at),
        <div className="toolbar"><button onClick={() => setPrevious(filing.accession)}>Use as previous</button>
        <button onClick={() => setCurrent(filing.accession)}>Use as current</button></div>])}/>
      : <p>No archived filings are eligible at this cutoff.</p>)}
    {restatement && <RestatementReview result={restatement}/>}
    {result && <>
      <Table label={filingChangesLabel(result.comparison)} columns={['Metric', 'Previous', 'Current', 'Change']}
        rows={result.comparison.changes.map(item => [title(item.metric), observation(item.previous), observation(item.current),
          item.delta === null ? title(item.reason ?? item.status) : plainDecimal(item.delta) + ' ' + title(item.delta_unit ?? '')])}/>
      <h3>Cited summary</h3>
      {result.explanation.claims.length > 0 && <ul>{result.explanation.claims.map(claim =>
        <li key={claim.text}>{claim.text}{' '}{claim.evidence_ids.map((id, index) => <span key={id}>
          {index > 0 ? ', ' : ''}<a href={'#source-' + id}>Source {index + 1}</a>
        </span>)}</li>)}</ul>}
      {result.explanation.withheld.length > 0 && <ul>{result.explanation.withheld.map(item =>
        <li key={item.metric}>{title(item.metric)}: {title(item.reason)}</li>)}</ul>}
      {result.comparison.source_cells.length > 0 && <Table label="Verified archived cells" columns={['Source cell', 'Value', 'Period end']}
        rows={result.comparison.source_cells.map(cell => [
          <a id={'source-' + cell.fact_id} href={cell.source_url} target="_blank" rel="noopener noreferrer">{cell.label}</a>,
          plainDecimal(cell.value) + ' ' + cell.unit, cell.period_end])}/>}
      <FilingDesk key={query} query={query}/>
    </>}
  </Panel>
}

function StrategyLab() {
  const [study, setStudy] = useState('factors')
  const [data, setData] = useState<Record<string, unknown> | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setError('')
    setData(null)
    void request<Record<string, unknown>>('strategy/' + study).then(value => {if (active) setData(value)}).catch(err => {if (active) setError(err.message)})
    return () => {active = false}
  }, [study])
  return <Panel heading="Point-in-time studies" action={<label className="inline">Study<select value={study} onChange={e => setStudy(e.target.value)}>
    <option value="factors">Factor diagnostics</option><option value="events">Event study</option><option value="regime">Market regime</option><option value="universe">Eligible universe</option>
  </select></label>}>
    <p className="muted">Frozen sample inputs</p>
    {data && <><Table label="Study results" columns={['Measure', 'Result']} rows={Object.entries(data)
      .filter(([, value]) => ['number', 'boolean', 'string'].includes(typeof value))
      .map(([key, value]) => [title(key), typeof value === 'number' ? Number(value.toPrecision(6)).toString() : String(value)])}/>
      <Details label="Full study and provenance" data={data}/></>}
    <Status error={error} text={!data && !error ? 'Running study…' : undefined}/>
  </Panel>
}

function PaperPortfolio() {
  const [result, setResult] = useState<Paper | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function run() {
    setLoading(true)
    setError('')
    try {setResult(await request<Paper>('paper/backtest'))}
    catch (problem) {setError((problem as Error).message)}
    finally {setLoading(false)}
  }
  return <Panel heading="Paper backtest" action={<button className="primary" disabled={loading} onClick={run}>{loading ? 'Running…' : 'Run fixture backtest'}</button>}>
    <p className="muted">Weekly simulated portfolio using frozen price fixtures and the shared risk and execution engine.</p>
    <Status error={error}/>
    {result && <>
      <div className="metrics">
        <div><span>Net return</span><strong>{percent(result.metrics.total_return)}</strong></div>
        <div><span>Benchmark return</span><strong>{percent(result.metrics.benchmark_return)}</strong></div>
        <div><span>Max drawdown</span><strong>{percent(result.metrics.max_drawdown)}</strong></div>
        <div><span>Execution costs</span><strong>{money(result.metrics.total_cost)}</strong></div>
      </div>
      <h3>Portfolio and benchmark value</h3>
      <Table label="Portfolio and benchmark value" columns={['As of', 'Portfolio NAV', 'Benchmark NAV']} rows={result.series.map(row => [shortDate(row.as_of), money(row.nav), money(row.benchmark_nav)])} />
      <h3>Final allocation</h3>
      <Table label="Final allocation" columns={['Ticker', 'Target', 'Risk-approved']} rows={result.positions.map(row => [String(row.ticker), percent(Number(row.proposed_weight)), percent(Number(row.final_weight))])}/>
      <h3>Reconciled P&L attribution</h3>
      <Table label="P&L attribution" columns={['Ticker', 'Holding P&L', 'Execution P&L', 'Fees', 'Net P&L']}
        rows={result.attribution.contributions.map(row => [row.ticker, money(row.holding_pnl), money(row.execution_pnl), money(row.fees), money(row.net_pnl)])}/>
      <p className="muted">Net P&L {money(result.attribution.net_pnl)} · Rounding {result.attribution.reconciliation_residual.toFixed(6)} USD</p>
      <Details label="Latest risk and reconciliation receipt" data={result.latest}/>
      <Details label="Agent activity" data={result.activity}/>
      <Details label="Cycle evidence" data={result.evidence}/>
      <code>{result.digest}</code>
    </>}
  </Panel>
}

function ResearchReplay() {
  const [report, setReport] = useState<DeskReport | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function run() {
    setLoading(true); setError('')
    try {setReport(await request('research/replay-audit'))}
    catch (problem) {setError((problem as Error).message)}
    finally {setLoading(false)}
  }
  return <Panel heading="Research desk audit" action={<button onClick={run} disabled={loading}>{loading ? 'Running…' : 'Replay research audit'}</button>}>
    <p className="muted">Inspect the frozen multi-agent replay, approved sources and forecast audit.</p>
    <Status error={error}/>
    {report && <>
      <p>{report.case_id} · {shortDate(report.as_of)} · Audit {report.audit_status}</p>
      <Table label="Audited research stages" columns={['Stage', 'Status', 'Recorded model', 'Audited claims']}
        rows={report.stages.map(row => [title(row.role), title(row.status), row.actual_model ?? '—', row.audited_claim_ids.length])}/>
      <Table label="Forecast audit" columns={['Ticker', 'Status', 'Abstention reason']}
        rows={report.forecasts.map(row => [row.ticker, title(row.status), row.abstain_reason ?? '—'])}/>
      <Details label="Audited claims and original evidence links" data={{claims: report.claims, evidence: report.sources, digest: report.dossier_hash}}/>
    </>}
  </Panel>
}

type CostScenario = {fill_count: number; total_cost: number; total_return: number; benchmark_return: number; arithmetic_excess_return: number}
type CostStudy = {base: CostScenario; stress: CostScenario; content_hash: string; excess_return_sign_flip: boolean}

function Experiments() {
  const [study, setStudy] = useState<CostStudy | null>(null)
  const [runningCost, setRunningCost] = useState(false)
  const [costError, setCostError] = useState('')
  const [result, setResult] = useState<Record<string, unknown> | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  async function run() {
    setLoading(true); setError('')
    try {setResult(await request('experiments/forecast-baselines'))}
    catch (problem) {setError((problem as Error).message)}
    finally {setLoading(false)}
  }
  async function runCost() {
    setRunningCost(true); setCostError('')
    try {setStudy(await request('experiments/execution-costs'))}
    catch (problem) {setCostError((problem as Error).message)}
    finally {setRunningCost(false)}
  }
  return <div className="stack"><Panel heading="Forecast baselines" action={<button className="primary" onClick={run} disabled={loading}>{loading ? 'Evaluating…' : 'Evaluate fixture'}</button>}>
    <p className="muted">Walk-forward comparison on illustrative point-in-time observations. Candidate results require independent promotion review.</p>
    <Status error={error}/>
    {result && <><Table label="Experiment receipt" columns={['Field', 'Value']} rows={Object.entries(result)
      .filter(([, value]) => typeof value === 'string' || typeof value === 'number')
      .map(([key, value]) => [title(key), String(value)])}/>
      <Details label="Evaluation metrics, folds and coverage" data={result}/></>}
  </Panel><Panel heading="Execution cost sensitivity" action={<button className="primary" onClick={runCost} disabled={runningCost}>
    {runningCost ? 'Running scenarios…' : 'Run cost scenarios'}</button>}>
    <p className="muted">Re-execute the frozen backtest at base and doubled fees and slippage.</p>
    <Status error={costError}/>
    {study && <><Table label="Execution cost scenarios" columns={['Scenario', 'Fills', 'Total cost', 'Net return', 'Benchmark', 'Excess return']}
      rows={([['Base', study.base], ['Doubled costs', study.stress]] as const).map(([label, row]) =>
        [label, row.fill_count, money(row.total_cost), percent(row.total_return), percent(row.benchmark_return), percent(row.arithmetic_excess_return)])}/>
      {study.excess_return_sign_flip && <p>Excess return changes sign between the tested cost settings.</p>}
      <Details label="Cost study receipt" data={study}/></>}
  </Panel></div>
}

function App() {
  const [view, setView] = useState<View>(() => {
    const query = new URLSearchParams(location.search)
    return query.has('workspace') || query.has('run') ? 'Research workspace' : 'Company research'
  })
  const [companies, setCompanies] = useState<Company[]>([])
  const [ticker, setTicker] = useState('CMPD')
  const [vintage, setVintage] = useState('cmpd')
  const [selected, setSelected] = useState('cmpd')
  const [dossier, setDossier] = useState<Dossier | null>(null)
  const [watchlist, setWatchlist] = useState<string[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const company = companies.find(item => item.vintage === selected)
  useEffect(() => {
    void Promise.all([request<Company[]>('companies'), request<string[]>('watchlist')])
      .then(([items, watch]) => {setCompanies(items); setWatchlist(watch)})
      .catch(problem => setError(problem.message))
  }, [])
  useEffect(() => {
    let active = true
    setLoading(true); setError(''); setDossier(null)
    void request<Dossier>('dossiers/' + encodeURIComponent(selected)).then(value => {if (active) setDossier(value)})
      .catch(problem => {if (active) setError(problem.message)})
      .finally(() => {if (active) setLoading(false)})
    return () => {active = false}
  }, [selected])
  function choose(next: string) {
    const first = companies.find(item => item.ticker === next)
    if (first) {setTicker(next); setVintage(first.vintage)}
  }
  async function toggleWatch(item: string) {
    try {setWatchlist(await request('watchlist/' + encodeURIComponent(item), {method: watchlist.includes(item) ? 'DELETE' : 'PUT'}))}
    catch (problem) {setError((problem as Error).message)}
  }
  function navigate(next: View) {
    const page = new URL(location.href)
    if (next === 'Research workspace') page.searchParams.set('workspace', '1')
    else {
      page.searchParams.delete('workspace')
      page.searchParams.delete('run')
    }
    window.history.replaceState(null, '', page)
    setView(next)
  }
  const researchView = view === 'Company research' || view === 'Filing review'
  return <div className="workspace">
    <aside className="rail"><div className="brand"><span className="mark">A</span>AegisQuant</div>
      <nav aria-label="Research terminal">{views.map((name, index) => <button key={name} aria-current={view === name ? 'page' : undefined} onClick={() => navigate(name)}>
        <span className="nav-icon" aria-hidden="true">{['⌁', '▤', '▣', '◇', '▥', '⊞'][index]}</span>{name}
      </button>)}</nav>
      <section className="watch"><h2>Watchlist</h2>{watchlist.length ? <ul>{watchlist.map(item => <li key={item}>
        <button onClick={() => {choose(item); setSelected(companies.find(entry => entry.ticker === item)!.vintage); navigate('Company research')}}>{item}</button>
      </li>)}</ul> : <p>No companies saved.</p>}</section>
    </aside>
    <div className="screen"><header><span>Research terminal</span><span className="provenance">Synthetic fixtures <b>·</b> Paper only</span></header>
      <main><div className="page-heading"><h1>{view}</h1>{company && researchView && <a className="button" href={'/v1/dossiers/' + company.vintage + '/report'}>Export report</a>}</div>
      {researchView && <><form className="toolbar filter" onSubmit={e => {e.preventDefault(); setSelected(vintage)}}>
        <label>Company<select value={ticker} onChange={e => choose(e.target.value)}>{[...new Set(companies.map(item => item.ticker))].map(item => <option key={item} value={item}>{item}</option>)}</select></label>
        <label>Filing vintage<select value={vintage} onChange={e => setVintage(e.target.value)}>{companies.filter(item => item.ticker === ticker).map(item =>
          <option value={item.vintage} key={item.vintage}>{shortDate(item.as_of)}</option>)}</select></label>
        <button className="primary" type="submit" disabled={loading || !companies.length}>Run research</button>
        {company && <button type="button" onClick={() => void toggleWatch(company.ticker)}>{watchlist.includes(company.ticker) ? 'Remove from watchlist' : 'Add to watchlist'}</button>}
      </form>
      <Status error={error} text={loading ? 'Loading dossier…' : undefined}/>
      {dossier && company && <><div className="issuer"><div><span className="ticker">{company.ticker}</span><h2>{company.company}</h2></div>
        <span className="muted">As of {shortDate(company.as_of)} · {title(dossier.release_status)}</span></div>
        <div className="desk-grid"><div className="stack">
          {view === 'Company research' && <><ValuationPanel key={selected} dossier={dossier}/><Statements key={selected} dossier={dossier}/></>}
          <EvidencePanel dossier={dossier}/>
          {dossier.thesis && <Panel heading="Investment thesis"><Details label="Claims, catalysts and risks" data={dossier.thesis}/></Panel>}
          <Panel heading="Research transparency">
            <Table label="Specialist activity" columns={['Specialist', 'Claims']} rows={dossier.specialist_artifacts.map(item => [title(item.role), item.claims.length])}/>
            {dossier.known_gaps.length > 0 && <ul>{dossier.known_gaps.map(item => <li key={item}>{item}</li>)}</ul>}
          </Panel>
        </div><div className="stack"><ReviewDesk key={selected} company={company} dossier={dossier}/></div></div>
      </>}</>}
      {view === 'Filing review' && <div className="archive-panel"><ArchivedFilings/></div>}
      {view === 'Research workspace' && <ResearchWorkspace onOpenDossier={(nextTicker, nextVintage) => {
        setTicker(nextTicker)
        setVintage(nextVintage)
        setSelected(nextVintage)
        navigate('Company research')
      }}/>}
      {view === 'Strategy lab' && <div className="stack"><StrategyLab/><ResearchReplay/></div>}
      {view === 'Paper portfolio' && <PaperPortfolio/>}
      {view === 'Experiments' && <Experiments/>}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')!).render(<App/>)
