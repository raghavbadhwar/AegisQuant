import {useEffect, useRef, useState} from 'react'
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

type Draft = {
  question: string
  operationId: string
  receiptHash: string | null
  resumable: boolean
  submitted: boolean
}
const defaultQuestion = 'What was the change in gross margin between these filings?'

function newDraft(question = defaultQuestion): Draft {
  return {question, operationId: crypto.randomUUID(), receiptHash: null, resumable: true, submitted: false}
}

function loadDraft(key: string): Draft {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) ?? 'null') as Partial<Draft> | null
    if (typeof value?.question === 'string' && typeof value.operationId === 'string') {
      const receiptHash = typeof value.receiptHash === 'string' ? value.receiptHash : null
      // Older drafts may already have reached the legacy API using this ID.
      return {
        question: value.question,
        operationId: value.operationId,
        receiptHash,
        resumable: value.resumable === true,
        submitted: Boolean(receiptHash) || value.submitted !== false,
      }
    }
  } catch {
    // An unreadable draft cannot be recovered.
  }
  return newDraft()
}

async function openReceipt(hash: string, signal: AbortSignal): Promise<ReviewReceipt> {
  const result = await request<ReviewReceipt>('filings/desk/' + encodeURIComponent(hash), {signal})
  if (result.receipt_hash !== hash) throw new Error('The saved filing review receipt did not match its ID.')
  return result
}

export function FilingDesk({query}: {query: string}) {
  const key = 'aegis-filing-desk-' + query
  const [draft, setDraft] = useState(() => loadDraft(key))
  const [receipt, setReceipt] = useState<ReviewReceipt | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(Boolean(draft.receiptHash))
  const pending = useRef<AbortController | null>(null)
  const savedOnMount = useRef(draft.receiptHash)

  function saveDraft(next: Draft) {
    try {
      sessionStorage.setItem(key, JSON.stringify(next))
    } catch {
      throw new Error('The browser could not save this draft. Enable session storage and try again.')
    }
    setDraft(next)
  }

  function startDraft(next: Draft) {
    try {
      saveDraft(next)
      setError('')
      setReceipt(null)
    } catch (problem) {
      setError((problem as Error).message)
    }
  }

  useEffect(() => {
    const saved = savedOnMount.current
    if (saved) {
      const controller = new AbortController()
      pending.current = controller
      void openReceipt(saved, controller.signal)
        .then(result => {if (!controller.signal.aborted) setReceipt(result)})
        .catch(problem => {
          if (!controller.signal.aborted) setError(receiptLookupError(problem))
        })
        .finally(() => {
          if (!controller.signal.aborted) {
            pending.current = null
            setBusy(false)
          }
        })
    }
    return () => pending.current?.abort()
  }, [])

  async function review(event: FormEvent) {
    event.preventDefault()
    if (pending.current || receipt) return
    const controller = new AbortController()
    pending.current = controller
    setError('')
    setBusy(true)
    try {
      if (draft.receiptHash) {
        const result = await openReceipt(draft.receiptHash, controller.signal)
        if (!controller.signal.aborted) setReceipt(result)
        return
      }
      const submitted = {...draft, submitted: true}
      saveDraft(submitted)
      const inputs = Object.fromEntries(new URLSearchParams(query))
      const result = await request<ReviewReceipt>('filings/desk', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        signal: controller.signal,
        body: JSON.stringify({
          ...inputs,
          question: submitted.question,
          operation_id: submitted.operationId,
          ...(submitted.resumable ? {resumable: true} : {}),
        }),
      })
      if (!controller.signal.aborted) {
        saveDraft({...submitted, receiptHash: result.receipt_hash})
        setReceipt(result)
      }
    } catch (problem) {
      if (!controller.signal.aborted) {
        const message = (problem as Error).message
        setError(draft.receiptHash ? receiptLookupError(problem) : message.startsWith('Could not reach the terminal')
          ? 'Could not reach the terminal. Resume the same model review to retry.'
          : message)
      }
    } finally {
      if (!controller.signal.aborted) {
        pending.current = null
        setBusy(false)
      }
    }
  }

  return <section className="filing-desk" aria-label="Model-assisted filing review">
    <h3>Model-assisted filing review</h3>
    <p className="muted">The configured provider receives your question and eligible filing excerpts.</p>
    <form onSubmit={review}>
      <label>Filing research question
        <input value={draft.question} required maxLength={600} disabled={busy || draft.submitted} onChange={event => startDraft({...draft, question: event.target.value})}/>
      </label>
      <div className="toolbar">
        <button type="submit" disabled={busy || !draft.question.trim() || Boolean(receipt)}>
          {draft.receiptHash ? 'Open saved review' : draft.submitted ? 'Resume model review' : 'Run model review'}
        </button>
        {draft.submitted && <button type="button" disabled={busy} onClick={() => startDraft(newDraft(draft.question))}>Start another review</button>}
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

function receiptLookupError(problem: unknown): string {
  const message = (problem as Error).message
  return message.startsWith('Could not reach the terminal')
    ? 'Could not reach the terminal. Open the saved review to retry.'
    : message
}
