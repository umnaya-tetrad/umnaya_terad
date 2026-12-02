import { useEffect, useRef, useState, type PointerEvent, type TouchEvent } from 'react'

type Target = { from: number; to: number }
type Gesture = Target & { id: number; kind: 'pointer' | 'touch'; startX: number; startY: number; y: number; active: boolean }

const DRAG_DISTANCE = 6
const SCROLL_EDGE = 64
const HOLD_MS = 320

export function usePaperDrag(drop: (from: number, to: number) => void) {
  const list = useRef<HTMLOListElement>(null)
  const gesture = useRef<Gesture | null>(null)
  const frame = useRef(0)
  const hold = useRef(0)
  const suppressClick = useRef(false)
  const [target, setTarget] = useState<Target | null>(null)

  useEffect(() => {
    const node = list.current
    // The first movement after a long press must be able to cancel native scrolling.
    function touchMove(event: globalThis.TouchEvent) {
      const current = gesture.current
      if (current?.kind !== 'touch') return
      const point = Array.from(event.changedTouches).find(touch => touch.identifier === current.id)
      if (!point) return
      if (current.active && event.cancelable) {
        event.preventDefault()
        trackAt(current, point.clientY)
      } else if (current.active ||
        Math.hypot(point.clientX - current.startX, point.clientY - current.startY) >= DRAG_DISTANCE) {
        cancel()
      }
    }
    node?.addEventListener('touchmove', touchMove, { passive: false })
    return () => {
      node?.removeEventListener('touchmove', touchMove)
      cancelAnimationFrame(frame.current)
      clearTimeout(hold.current)
    }
  }, [])

  function showTarget(current: Gesture) {
    const rows = list.current?.children
    if (!rows?.length) return
    let to = 0
    for (let index = 0; index < rows.length; index += 1) {
      if (index === current.from) continue
      const condition = rows[index].querySelector('.assessment-paper-read')
      const bounds = (condition ?? rows[index]).getBoundingClientRect()
      if (current.y < bounds.top + bounds.height / 2) break
      to += 1
    }
    current.to = to
    setTarget(previous => previous?.from === current.from && previous.to === to ? previous : { from: current.from, to })
  }

  function track() {
    frame.current = 0
    const current = gesture.current
    if (!current?.active) return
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
    if (event.pointerType === 'touch' || gesture.current || !event.isPrimary || event.button !== 0) return
    suppressClick.current = false
    event.currentTarget.setPointerCapture(event.pointerId)
    gesture.current = {
      from, to: from, id: event.pointerId, kind: 'pointer',
      startX: event.clientX, startY: event.clientY, y: event.clientY, active: false,
    }
  }

  function startTouch(event: TouchEvent<HTMLButtonElement>, from: number) {
    if (event.touches.length !== 1 || gesture.current) { cancel(); return }
    const point = event.changedTouches[0]
    if (!point) return
    suppressClick.current = false
    const current: Gesture = {
      from, to: from, id: point.identifier, kind: 'touch',
      startX: point.clientX, startY: point.clientY, y: point.clientY, active: false,
    }
    gesture.current = current
    hold.current = window.setTimeout(() => {
      if (gesture.current === current) activate(current)
    }, HOLD_MS)
  }

  function activate(current: Gesture) {
    current.active = true
    suppressClick.current = true
    setTarget({ from: current.from, to: current.from })
  }

  function trackAt(current: Gesture, y: number) {
    current.y = y
    if (!frame.current) frame.current = requestAnimationFrame(track)
  }

  function move(event: PointerEvent<HTMLOListElement>) {
    const current = gesture.current
    if (current?.kind !== 'pointer' || current.id !== event.pointerId) return
    if (!current.active && Math.abs(event.clientY - current.startY) >= DRAG_DISTANCE) activate(current)
    if (current.active) trackAt(current, event.clientY)
  }

  function cancel() {
    gesture.current = null
    clearTimeout(hold.current)
    cancelAnimationFrame(frame.current)
    frame.current = 0
    setTarget(null)
  }

  function finish(event: PointerEvent<HTMLOListElement>) {
    const current = gesture.current
    if (current?.kind === 'pointer' && current.id === event.pointerId) complete(current, event.clientY)
  }

  function finishTouch(event: TouchEvent<HTMLOListElement>) {
    const current = gesture.current
    if (current?.kind !== 'touch') return
    const point = Array.from(event.changedTouches).find(touch => touch.identifier === current.id)
    if (point) complete(current, point.clientY)
  }

  function complete(current: Gesture, y: number) {
    if (current.active) {
      current.y = y
      showTarget(current)
    }
    cancel()
    if (current.active && current.from !== current.to) drop(current.from, current.to)
  }

  function interrupted(event: PointerEvent<HTMLOListElement>) {
    if (gesture.current?.kind === 'pointer' && gesture.current.id === event.pointerId) cancel()
  }

  function consumeClick() {
    const consumed = suppressClick.current
    suppressClick.current = false
    return consumed
  }

  return { list, target, start, startTouch, move, finish, finishTouch, cancel, interrupted, consumeClick }
}
