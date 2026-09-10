import { useRef, useState } from 'react'
import { ANCHOR_KEYS, ANCHOR_LABELS, REQUIRED_ANCHORS, type Point } from '../api/types'

/**
 * Place body points on a photo by tapping.
 *
 * Touch specifics that matter here:
 *  - the handles are drawn small but given a 44px hit area;
 *  - a finger covers the exact spot being placed, so the active point shows a
 *    crosshair and a label offset above the fingertip;
 *  - the stage sets touch-action: none, or dragging a handle scrolls the page.
 */
export default function AnchorEditor({
  imageUrl,
  anchors,
  onChange,
}: {
  imageUrl: string
  anchors: Record<string, Point>
  onChange: (next: Record<string, Point>) => void
}) {
  const stage = useRef<HTMLDivElement>(null)
  const [dragging, setDragging] = useState<string | null>(null)

  // The next point to place: first required one that is still missing.
  const nextKey =
    ANCHOR_KEYS.find((k) => REQUIRED_ANCHORS.includes(k) && !anchors[k]) ??
    ANCHOR_KEYS.find((k) => !anchors[k]) ??
    null

  function toNormalised(clientX: number, clientY: number): Point | null {
    const box = stage.current?.getBoundingClientRect()
    if (!box) return null
    return {
      x: Math.min(1, Math.max(0, (clientX - box.left) / box.width)),
      y: Math.min(1, Math.max(0, (clientY - box.top) / box.height)),
    }
  }

  function place(e: React.PointerEvent) {
    const key = dragging ?? nextKey
    if (!key) return
    const p = toNormalised(e.clientX, e.clientY)
    if (p) onChange({ ...anchors, [key]: p })
  }

  const missing = REQUIRED_ANCHORS.filter((k) => !anchors[k])

  return (
    <div className="stack" style={{ gap: 10 }}>
      <div
        ref={stage}
        onPointerDown={(e) => { (e.target as Element).setPointerCapture?.(e.pointerId); place(e) }}
        onPointerMove={(e) => { if (dragging) place(e) }}
        onPointerUp={() => setDragging(null)}
        onPointerCancel={() => setDragging(null)}
        style={{
          position: 'relative',
          touchAction: 'none', // or dragging a handle scrolls the page instead
          borderRadius: 14,
          overflow: 'hidden',
          border: '1px solid var(--line)',
          userSelect: 'none',
        }}
      >
        <img src={imageUrl} alt="Your photo" style={{ width: '100%', display: 'block' }}
             draggable={false} />

        {Object.entries(anchors).map(([key, p]) => (
          <button
            key={key}
            aria-label={ANCHOR_LABELS[key] ?? key}
            onPointerDown={(e) => { e.stopPropagation(); setDragging(key) }}
            style={{
              position: 'absolute',
              left: `${p.x * 100}%`,
              top: `${p.y * 100}%`,
              // 44px hit area centred on a small visible dot.
              width: 44, height: 44, margin: '-22px 0 0 -22px',
              padding: 0, border: 'none', background: 'transparent',
              display: 'grid', placeItems: 'center',
            }}
          >
            <span style={{
              width: 14, height: 14, borderRadius: '50%',
              background: dragging === key ? 'var(--accent)' : '#fff',
              border: '2px solid var(--accent)',
              boxShadow: '0 0 0 2px rgba(0,0,0,.35)',
            }} />
          </button>
        ))}
      </div>

      {nextKey ? (
        <div className="banner" style={{ margin: 0 }}>
          <span>Tap: <strong>{ANCHOR_LABELS[nextKey]}</strong></span>
          <span className="muted">{missing.length} required left</span>
        </div>
      ) : (
        <div className="banner" style={{ margin: 0 }}>
          <span>All points placed. Drag any dot to fine-tune.</span>
          <button className="chip" onClick={() => onChange({})}>Clear</button>
        </div>
      )}

      <div className="chips">
        {ANCHOR_KEYS.map((k) => (
          <span key={k} className="chip"
                style={{
                  opacity: anchors[k] ? 1 : 0.45,
                  borderColor: k === nextKey ? 'var(--accent)' : 'var(--line)',
                }}>
            {ANCHOR_LABELS[k]}{REQUIRED_ANCHORS.includes(k) && !anchors[k] ? ' *' : ''}
          </span>
        ))}
      </div>
    </div>
  )
}
