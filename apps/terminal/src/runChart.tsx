import {useEffect, useMemo, useRef, useState} from 'react'
import type {PointerEvent} from 'react'
import {money, percent, shortDate} from './api'

export type Curve = {
  name: string
  color: string
  points: {at: string; value: number}[]
}

const compact = new Intl.NumberFormat('en-US', {
  style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1,
})
const leftMargin = 58
const rightMargin = 16

export function RunChart({curves, label, unit = 'currency'}: {curves: Curve[]; label: string; unit?: 'currency' | 'percent'}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const observations = useMemo(() => [...new Set(curves.flatMap(curve =>
    curve.points.map(point => Date.parse(point.at))))].sort((a, b) => a - b), [curves])
  const [selection, setSelection] = useState<number>()
  const index = Math.min(selection ?? observations.length - 1, observations.length - 1)
  const selected = observations[index]
  const selectedLabel = selected === undefined ? '' : new Date(selected).toISOString().replace('T', ' ').slice(0, 16) + ' UTC'
  const formatValue = unit === 'percent' ? percent : money

  function selectByPointer(event: PointerEvent<HTMLCanvasElement>) {
    if (!observations.length) return
    const bounds = event.currentTarget.getBoundingClientRect()
    const first = observations[0]
    const span = observations[observations.length - 1] - first
    const at = first + span * (event.clientX - bounds.left - leftMargin) / (bounds.width - leftMargin - rightMargin)
    const nearest = observations.reduce((best, timestamp, candidate) =>
      Math.abs(timestamp - at) < Math.abs(observations[best] - at) ? candidate : best, 0)
    setSelection(nearest)
  }

  useEffect(() => {
    const element = canvas.current
    if (!element || !observations.length) return
    const ctx = element.getContext('2d')
    if (!ctx) return

    function paint() {
      if (!element || !ctx) return
      const width = element.clientWidth
      const height = element.clientHeight
      if (!width || !height) return
      const dpr = window.devicePixelRatio || 1
      element.width = Math.round(width * dpr)
      element.height = Math.round(height * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      const left = leftMargin
      const right = width - rightMargin
      const top = 12
      const bottom = height - 28
      const values = curves.flatMap(curve => curve.points.map(point => point.value))
      const low = Math.min(...values)
      const high = Math.max(...values)
      const padding = Math.max((high - low) * .10, unit === 'percent' ? .001 : 1)
      const bottomValue = low - padding
      const topValue = unit === 'percent' ? 0 : high + padding
      const first = observations[0]
      const last = observations[observations.length - 1]
      const x = (date: number) => left + (date - first) / Math.max(last - first, 1) * (right - left)
      const y = (value: number) => bottom - (value - bottomValue) / (topValue - bottomValue) * (bottom - top)
      ctx.font = '11px system-ui'
      ctx.fillStyle = '#c0cbdc'
      ctx.strokeStyle = '#293950'
      ctx.textAlign = 'right'
      for (let tick = 0; tick <= 4; tick++) {
        const value = bottomValue + (topValue - bottomValue) * tick / 4
        const position = y(value)
        ctx.beginPath()
        ctx.moveTo(left, position)
        ctx.lineTo(right, position)
        ctx.stroke()
        ctx.fillText(unit === 'percent' ? percent(value) : compact.format(value), left - 7, position + 4)
      }
      ctx.textAlign = 'left'
      ctx.fillText(shortDate(new Date(first).toISOString()), left, height - 6)
      if (first !== last) {
        ctx.textAlign = 'right'
        ctx.fillText(shortDate(new Date(last).toISOString()), right, height - 6)
      }

      ctx.strokeStyle = '#7385a0'
      ctx.setLineDash([4, 4])
      ctx.beginPath()
      ctx.moveTo(x(selected), top)
      ctx.lineTo(x(selected), bottom)
      ctx.stroke()
      ctx.setLineDash([])

      for (const curve of curves) {
        ctx.beginPath()
        ctx.strokeStyle = curve.color
        ctx.fillStyle = curve.color
        ctx.lineWidth = 2
        for (const [position, point] of curve.points.entries()) {
          const at = x(Date.parse(point.at))
          if (position === 0) ctx.moveTo(at, y(point.value))
          else ctx.lineTo(at, y(point.value))
        }
        ctx.stroke()
        const point = curve.points.find(item => Date.parse(item.at) === selected)
        if (point) {
          ctx.beginPath()
          ctx.arc(x(selected), y(point.value), 4, 0, Math.PI * 2)
          ctx.fill()
        }
      }
    }
    const observer = new ResizeObserver(paint)
    observer.observe(element)
    paint()
    return () => observer.disconnect()
  }, [curves, observations, selected, unit])

  return <div className="run-chart">
    <ul className="chart-legend" aria-label="Chart series">{curves.map(curve =>
      <li key={curve.name}><span className="chart-key" data-series={curve.name} aria-hidden="true"/>{curve.name}</li>
    )}</ul>
    <canvas ref={canvas} role="img" aria-label={label}
      onPointerMove={event => {if (event.pointerType === 'mouse') selectByPointer(event)}}
      onPointerDown={selectByPointer}/>
    {observations.length > 0 && <>
      <label className="chart-observation">Chart observation
        <input type="range" min={0} max={observations.length - 1} value={index} aria-valuetext={selectedLabel}
          onChange={event => setSelection(Number(event.target.value))}/>
      </label>
      <div className="chart-values">
        <strong>{selectedLabel}</strong>
        {curves.map(curve => {
          const point = curve.points.find(item => Date.parse(item.at) === selected)
          return <span key={curve.name}>{curve.name} <b>{point ? formatValue(point.value) : '—'}</b></span>
        })}
      </div>
    </>}
  </div>
}
