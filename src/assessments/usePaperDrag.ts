import { useEffect, useRef, useState, type PointerEvent } from 'react'

type Target = { from: number; to: number }
type Gesture = Target & { pointer: number; start: number; y: number; moved: boolean }

const DRAG_DISTANCE = 6
const SCROLL_EDGE = 64

export function usePaperDrag(drop: (from: number, to: number) => void) {
  const list = useRef<HTMLOListElement>(null)
  const gesture = useRef<Gesture | null>(null)
  const frame = useRef(0)
  const [target, setTarget] = useState<Target | null>(null)

  useEffect(() => () => cancelAnimationFrame(frame.current), [])

  function showTarget(current: Gesture) {
    const rows = list.current?.children
    if (!rows?.length) return
    let to = 0
    for (let index = 0; index < rows.length; index += 1) {
      if (index === current.from) continue
      const bounds = rows[index].getBoundingClientRect()
      if (current.y < bounds.top + bounds.height / 2) break
      to += 1
    }
    current.to = to
    setTarget(previous => previous?.from === current.from && previous.to === to ? previous : { from: current.from, to })
  }

  function track() {
    frame.current = 0
    const current = gesture.current
    if (!current?.moved) return
    const top = document.querySelector('.masthead')?.getBoundingClientRect().bottom ?? 0
    const bottom = document.documentElement.clientHeight
    const distance = current.y < top + SCROLL_EDGE ? current.y - top - SCROLL_EDGE
      : Math.max(0, current.y - bottom + SCROLL_EDGE)
    const scrollBefore = window.scrollY
    if (distance) window.scrollBy(0, Math.sign(distance) * Math.min(20, Math.ceil(Math.abs(distance) / 4)))
    showTarget(current)
    if (window.scrollY !== scrollBefore) frame.current = requestAnimationFrame(track)
  }

  function start(event: PointerEvent<HTMLButtonElement>, from: number) {
    const node = list.current
    if (!node || gesture.current || !event.isPrimary || event.button !== 0) return
    // The list keeps capture even when the grip is released outside the page preview.
    node.setPointerCapture(event.pointerId)
    gesture.current = { from, to: from, start: event.clientY, y: event.clientY, pointer: event.pointerId, moved: false }
  }

  function move(event: PointerEvent<HTMLOListElement>) {
    const current = gesture.current
    if (!current || current.pointer !== event.pointerId) return
    current.y = event.clientY
    current.moved ||= Math.abs(current.y - current.start) >= DRAG_DISTANCE
    if (current.moved && !frame.current) frame.current = requestAnimationFrame(track)
  }

  function cancel() {
    const current = gesture.current
    if (!current) return
    gesture.current = null
    cancelAnimationFrame(frame.current)
    frame.current = 0
    if (list.current?.hasPointerCapture(current.pointer)) list.current.releasePointerCapture(current.pointer)
    setTarget(null)
  }

  function finish(event: PointerEvent<HTMLOListElement>) {
    const current = gesture.current
    if (!current || current.pointer !== event.pointerId) return
    if (current.moved) {
      current.y = event.clientY
      showTarget(current)
    }
    cancel()
    if (current.moved && current.from !== current.to) drop(current.from, current.to)
  }

  function interrupted(event: PointerEvent<HTMLOListElement>) {
    if (gesture.current?.pointer === event.pointerId &&
        (event.type === 'pointercancel' || event.target === event.currentTarget)) cancel()
  }

  return { list, target, start, move, finish, cancel, interrupted }
}
