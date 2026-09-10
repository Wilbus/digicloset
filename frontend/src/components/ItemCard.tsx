import { useState } from 'react'
import { api } from '../api/client'
import { CATEGORY_LABELS, CATEGORY_ORDER, type Category, type Item } from '../api/types'

/**
 * A garment in the closet. Nothing chosen during triage is final: name and
 * category are both editable here without re-uploading.
 */
export default function ItemCard({ item, onChanged }: { item: Item; onChanged: () => void }) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(item.name ?? '')
  const [busy, setBusy] = useState(false)

  async function save(patch: Parameters<typeof api.updateItem>[1]) {
    setBusy(true)
    try {
      await api.updateItem(item.id, patch)
      onChanged()
    } finally {
      setBusy(false)
      setEditing(false)
    }
  }

  async function remove() {
    if (!confirm(`Delete "${item.name ?? 'this item'}"? This cannot be undone.`)) return
    setBusy(true)
    await api.deleteItem(item.id)
    onChanged()
  }

  if (editing) {
    return (
      <div className="card">
        <div className="card-body stack" style={{ gap: 10 }}>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            aria-label="Item name"
            autoFocus
            enterKeyHint="done"
            onKeyDown={(e) => { if (e.key === 'Enter') void save({ name }) }}
          />
          <select
            value={item.category ?? ''}
            onChange={(e) => void save({ category: e.target.value as Category })}
            aria-label="Category"
          >
            {CATEGORY_ORDER.map((c) => (
              <option key={c} value={c}>{CATEGORY_LABELS[c]}</option>
            ))}
          </select>
          <div className="row">
            <button className="btn btn-primary" disabled={busy} onClick={() => void save({ name })}>
              Save
            </button>
            <button className="btn" onClick={() => setEditing(false)}>Cancel</button>
          </div>
          <button className="btn btn-danger" onClick={remove}>Delete</button>
        </div>
      </div>
    )
  }

  return (
    <div className="card">
      {item.status === 'processing' && <span className="badge">Cutting out…</span>}
      {item.status === 'failed' && <span className="badge failed">Cutout failed</span>}

      {item.status === 'ready' || item.status === 'processing' ? (
        <img className="card-img" src={api.imageUrl(item.id, 'thumb')} alt={item.name ?? ''}
             loading="lazy" />
      ) : (
        <img className="card-img" src={api.imageUrl(item.id, 'original')} alt={item.name ?? ''}
             loading="lazy" />
      )}

      <div className="card-body">
        <p className="card-name">{item.name}</p>
        <p className="card-meta">
          {item.category ? CATEGORY_LABELS[item.category] : 'Unsorted'}
          {item.brand ? ` · ${item.brand}` : ''}
        </p>
        <div className="row" style={{ marginTop: 8 }}>
          {/* Visible, not hover-revealed: there is no hover on a phone. */}
          <button className="chip" onClick={() => setEditing(true)}>Edit</button>
          {item.status === 'failed' && (
            <button className="chip" onClick={() => api.reprocess(item.id).then(onChanged)}>
              Retry
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
