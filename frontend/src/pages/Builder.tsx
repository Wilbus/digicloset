import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, ApiError } from '../api/client'
import {
  CATEGORY_LABELS,
  CATEGORY_ORDER,
  type Category,
  type Item,
  type OutfitItem,
  type Person,
} from '../api/types'

type Chosen = Partial<Record<Category, string>>
type Override = { scale?: number; x?: number; y?: number }

export default function Builder() {
  const [items, setItems] = useState<Item[]>([])
  const [people, setPeople] = useState<Person[]>([])
  const [chosen, setChosen] = useState<Chosen>({})
  const [overrides, setOverrides] = useState<Record<string, Override>>({})
  const [mode, setMode] = useState<'flatlay' | 'person'>('flatlay')
  const [personId, setPersonId] = useState<string | null>(null)
  const [preview, setPreview] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [openSlot, setOpenSlot] = useState<Category | null>(null)
  const [tuning, setTuning] = useState<Category | null>(null)
  const lastUrl = useRef<string | null>(null)

  useEffect(() => {
    void api.listItems().then((all) => setItems(all.filter((i) => i.status === 'ready')))
    void api.listPersons().then((p) => {
      setPeople(p)
      setPersonId(p.find((x) => x.is_default)?.id ?? p[0]?.id ?? null)
    })
  }, [])

  const selectedIds = useMemo(
    () => CATEGORY_ORDER.map((c) => chosen[c]).filter((v): v is string => Boolean(v)),
    [chosen],
  )

  const renderPreview = useCallback(async () => {
    if (!selectedIds.length) {
      setPreview(null)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const byItem: Record<string, object> = {}
      for (const [cat, id] of Object.entries(chosen)) {
        if (id && overrides[cat as Category]) byItem[id] = overrides[cat as Category]!
      }
      const url = await api.preview(mode, {
        item_ids: selectedIds,
        person_id: mode === 'person' ? (personId ?? undefined) : undefined,
        overrides: byItem,
      })
      // Release the previous blob so a long session does not leak memory.
      if (lastUrl.current) URL.revokeObjectURL(lastUrl.current)
      lastUrl.current = url
      setPreview(url)
    } catch (err) {
      setPreview(null)
      setError(err instanceof ApiError ? err.message : 'Could not render preview')
    } finally {
      setBusy(false)
    }
  }, [selectedIds, mode, personId, chosen, overrides])

  // Debounced: dragging a slider should not fire a render per pixel.
  useEffect(() => {
    const t = setTimeout(() => void renderPreview(), 180)
    return () => clearTimeout(t)
  }, [renderPreview])

  function pick(category: Category, itemId: string | null) {
    setChosen((prev) => {
      const next = { ...prev }
      if (itemId) next[category] = itemId
      else delete next[category]
      return next
    })
    setOpenSlot(null)
  }

  function adjust(category: Category, patch: Override) {
    setOverrides((prev) => ({ ...prev, [category]: { ...prev[category], ...patch } }))
  }

  async function save() {
    const payload: OutfitItem[] = CATEGORY_ORDER.flatMap((c) => {
      const id = chosen[c]
      if (!id) return []
      const o = overrides[c] ?? {}
      return [{ item_id: id, scale: o.scale ?? null, x: o.x ?? null, y: o.y ?? null }]
    })
    const name = prompt('Name this outfit', 'Untitled outfit')
    if (!name) return
    await api.saveOutfit({
      name,
      person_photo_id: mode === 'person' ? personId : null,
      items: payload,
    })
    alert('Outfit saved')
  }

  const byCategory = (c: Category) => items.filter((i) => i.category === c)
  const markedPeople = people.filter((p) => p.anchors)

  return (
    <div className="stack">
      <h1 style={{ margin: 0, fontSize: 22 }}>Build an outfit</h1>

      <div className="tabs">
        <button className={`tab ${mode === 'flatlay' ? 'active' : ''}`}
                onClick={() => setMode('flatlay')}>
          Flat lay
        </button>
        <button className={`tab ${mode === 'person' ? 'active' : ''}`}
                onClick={() => setMode('person')} disabled={!markedPeople.length}>
          On me
        </button>
      </div>

      {mode === 'person' && !markedPeople.length && (
        <div className="banner">
          <span>Add a photo of yourself and place the body points first.</span>
        </div>
      )}

      {mode === 'person' && markedPeople.length > 1 && (
        <select value={personId ?? ''} onChange={(e) => setPersonId(e.target.value)}
                aria-label="Which photo">
          {markedPeople.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      )}

      <div style={{ position: 'relative', minHeight: 240 }}>
        {preview ? (
          <img src={preview} alt="Outfit preview"
               style={{ width: '100%', borderRadius: 14, background: '#fff', display: 'block' }} />
        ) : (
          <div className="empty">
            {busy ? <span className="spinner" style={{ margin: '0 auto' }} />
                  : 'Pick a garment for any slot to see the preview.'}
          </div>
        )}
        {busy && preview && (
          <span className="spinner" style={{ position: 'absolute', top: 12, right: 12 }} />
        )}
      </div>

      {error && <div className="error">{error}</div>}

      {/* One row per slot, like an equipment screen. */}
      <div className="stack" style={{ gap: 8 }}>
        {CATEGORY_ORDER.map((c) => {
          const id = chosen[c]
          const item = items.find((i) => i.id === id)
          return (
            <div key={c} className="banner" style={{ margin: 0 }}>
              <div className="row">
                {item ? (
                  <img src={api.imageUrl(item.id, 'thumb')} alt=""
                       style={{ width: 44, height: 44, objectFit: 'contain', background: '#fff',
                                borderRadius: 8 }} />
                ) : (
                  <div style={{ width: 44, height: 44, borderRadius: 8,
                                background: 'var(--surface-2)' }} />
                )}
                <div>
                  <div style={{ fontWeight: 550 }}>{CATEGORY_LABELS[c]}</div>
                  <div className="muted" style={{ fontSize: 13 }}>
                    {item?.name ?? 'Empty'}
                  </div>
                </div>
              </div>
              <div className="row">
                {item && (
                  <button className="chip" onClick={() => setTuning(tuning === c ? null : c)}>
                    Adjust
                  </button>
                )}
                <button className="chip" onClick={() => setOpenSlot(openSlot === c ? null : c)}>
                  {item ? 'Change' : 'Add'}
                </button>
              </div>
            </div>
          )
        })}
      </div>

      {tuning && chosen[tuning] && (
        <div className="stack" style={{ gap: 10 }}>
          <strong>Adjust {CATEGORY_LABELS[tuning]}</strong>
          <label className="muted" style={{ fontSize: 13 }}>
            Size
            <input type="range" min={0.5} max={2} step={0.02}
                   value={overrides[tuning]?.scale ?? 1}
                   onChange={(e) => adjust(tuning, { scale: Number(e.target.value) })} />
          </label>
          <label className="muted" style={{ fontSize: 13 }}>
            Up / down
            <input type="range" min={0} max={1} step={0.005}
                   value={overrides[tuning]?.y ?? 0.5}
                   onChange={(e) => adjust(tuning, { y: Number(e.target.value) })} />
          </label>
          <div className="row">
            <button className="chip" onClick={() => { setOverrides((p) => { const n = { ...p }; delete n[tuning]; return n }) }}>
              Reset
            </button>
            <button className="chip" onClick={() => setTuning(null)}>Done</button>
          </div>
        </div>
      )}

      {openSlot && (
        <div className="stack">
          <strong>Choose a {CATEGORY_LABELS[openSlot].toLowerCase()}</strong>
          {byCategory(openSlot).length === 0 ? (
            <p className="muted">Nothing in this slot yet.</p>
          ) : (
            <div className="grid">
              {chosen[openSlot] && (
                <button className="card" onClick={() => pick(openSlot, null)}>
                  <div className="card-body center muted" style={{ padding: 24 }}>Remove</div>
                </button>
              )}
              {byCategory(openSlot).map((item) => (
                <button key={item.id}
                        className={`card ${chosen[openSlot] === item.id ? 'selected' : ''}`}
                        onClick={() => pick(openSlot, item.id)}>
                  <img className="card-img" src={api.imageUrl(item.id, 'thumb')} alt="" />
                  <div className="card-body"><p className="card-name">{item.name}</p></div>
                </button>
              ))}
            </div>
          )}
        </div>
      )}

      <button className="btn btn-primary btn-block" disabled={!selectedIds.length} onClick={save}>
        Save outfit
      </button>
    </div>
  )
}
