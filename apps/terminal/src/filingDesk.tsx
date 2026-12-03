import {useEffect, useState} from 'react'
import type {FormEvent} from 'react'
import {request, title} from './api'
import {Status, Table} from './components'

type ReviewReceipt = {
  status: 'reviewed' | 'abstained' | 'failed'
  dataset_kind: 'archived' | 'synthetic' | 'user_provided'
  receipt_hash: string
  policy_application?: {release_hash: string} | null
  answer: {
    reason: string | null
    findings: {text: string; citations: {source_id: string; quote: string}[]}[]
  }
  attempts: {
    role: string
    status: string
    model: string | null
    provider_code: string | null
    total_tokens: number | null
    latency_ms: number
  }[]
}

type Draft = {question: string; operationId: string; receiptHash: string | null}
const defaultQuestion = 'What was the change in gross margin between these filings?'

function loadDraft(key: string): Draft {
  const stored = sessionStorage.getItem(key)
  if (stored) {
    try {
      const value = JSON.parse(stored) as Partial<Draft>
      if (typeof value.question === 'string' && typeof value.operationId === 'string') {
        return {...value, question: value.question, operationId: value.operationId, receiptHash: value.receiptHash ?? null}
      }
    } catch {
      sessionStorage.removeItem(key)
    }
  }
  return {question: defaultQuestion, operationId: crypto.randomUUID(), receiptHash: null}
}

export function FilingDesk({query}: {query: string}) {
  const key = 'aegis-filing-desk-' + query
  const [draft, setDraft] = useState(() => loadDraft(key))
  const [receipt, setReceipt] = useState<ReviewReceipt | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  function saveDraft(next: Draft) {
    setDraft(next)
    sessionStorage.setItem(key, JSON.stringify(next))
  }

  function editQuestion(question: string) {
    setError('')
    setReceipt(null)
    saveDraft({question, operationId: crypto.randomUUID(), receiptHash: null})
  }

  useEffect(() => {
    const saved = draft.receiptHash
    if (!saved) return
    let active = true
    setBusy(true)
    void request<ReviewReceipt>('filings/desk/' + encodeURIComponent(saved))
      .then(result => {if (active) setReceipt(result)})
      .catch(problem => {if (active) setError(problem.message)})
      .finally(() => {if (active) setBusy(false)})
    return () => {active = false}
  }, [])

  async function review(event: FormEvent) {
    event.preventDefault()
    setError('')
    setBusy(true)
    saveDraft(draft)
    try {
      const inputs = Object.fromEntries(new URLSearchParams(query))
      const result = await request<ReviewReceipt>('filings/desk', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...inputs, question: draft.question, operation_id: draft.operationId}),
      })
      setReceipt(result)
      saveDraft({...draft, receiptHash: result.receipt_hash})
    } catch (problem) {
      const message = (problem as Error).message
      setError(message.startsWith('Could not reach the terminal')
        ? 'Could not reach the terminal. Submit again to recover the same review.'
        : message)
    } finally {
      setBusy(false)
    }
  }

  return <section className="filing-desk" aria-label="Model-assisted filing review">
    <h3>Model-assisted filing review</h3>
    <p className="muted">The configured provider receives your question and eligible filing excerpts.</p>
    <form onSubmit={review}>
      <label>Filing research question
        <input value={draft.question} required maxLength={600} disabled={busy} onChange={event => editQuestion(event.target.value)}/>
      </label>
      <div className="toolbar">
        <button type="submit" disabled={busy || !draft.question.trim() || Boolean(receipt)}>Run model review</button>
        {receipt && <button type="button" onClick={() => editQuestion(draft.question)}>Start another review</button>}
      </div>
    </form>
    <Status text={busy ? 'Opening the filing review…' : undefined} error={error}/>
    {receipt && <div className="filing-model-result">
      <p role="status"><strong>{title(receipt.status)}</strong> · {title(receipt.dataset_kind)} evidence</p>
      {receipt.answer.reason && <p>{receipt.answer.reason}</p>}
      {receipt.answer.findings.map(finding => <div className="filing-model-finding" key={finding.text}>
        <blockquote>{finding.text}</blockquote>
        <details><summary>Verified citations</summary>
          <ul>{finding.citations.map(citation => <li key={citation.source_id + '-' + citation.quote}>
            <code>{citation.source_id}</code><p>{citation.quote}</p>
          </li>)}</ul>
        </details>
      </div>)}
      {receipt.attempts.length > 0 && <Table label="Filing model attempts"
        columns={['Stage', 'Status', 'Model', 'Tokens', 'Time']}
        rows={receipt.attempts.map(attempt => [
          title(attempt.role), title(attempt.provider_code ?? attempt.status), attempt.model ?? '—',
          attempt.total_tokens ?? '—', (attempt.latency_ms / 1000).toFixed(2) + ' s',
        ])}/>}
      {receipt.policy_application && <p className="muted">Policy release <code>{receipt.policy_application.release_hash}</code></p>}
      <div className="toolbar">
        <a href={'/v1/filings/desk/' + encodeURIComponent(receipt.receipt_hash)}>Open model review receipt</a>
        <a href={'/v1/filings/desk/' + encodeURIComponent(receipt.receipt_hash) + '/packet'}>Open evidence packet</a>
      </div>
    </div>}
  </section>
}
