import type {ReactNode} from 'react'

export function Panel({heading, children, action}: {heading: string; children: ReactNode; action?: ReactNode}) {
  return <section className="panel"><div className="panel-heading"><h2>{heading}</h2>{action}</div>{children}</section>
}

export function Table({columns, rows, label}: {columns: string[]; rows: ReactNode[][]; label: string}) {
  return <div className="scroll"><table aria-label={label}><thead><tr>{columns.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
    <tbody>{rows.map((row, index) => <tr key={index}>{row.map((cell, col) => <td key={col}>{cell}</td>)}</tr>)}</tbody>
  </table></div>
}

export function Status({error, text}: {error?: string; text?: string}) {
  return <><div role="status">{text}</div>{error && <p role="alert">{error}</p>}</>
}

export function Details({label, data}: {label: string; data: unknown}) {
  return <details><summary>{label}</summary><pre>{JSON.stringify(data, null, 2)}</pre></details>
}
