import { useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../api/client'
import type { Person } from '../api/types'
import { useSession } from '../session'

export default function Persons() {
  const { user, signOut } = useSession()
  const [people, setPeople] = useState<Person[]>([])
  const [busy, setBusy] = useState(false)
  const [removeBackground, setRemoveBackground] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  async function refresh() {
    const list = await api.listPersons()
    setPeople(list)
    return list
  }

  useEffect(() => { void refresh() }, [])

  async function upload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    setError(null)
    try {
      await api.uploadPerson(file, removeBackground)
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not upload that photo')
    } finally {
      setBusy(false)
    }
  }

  async function remove(person: Person) {
    if (!confirm(`Delete ${person.name}?`)) return
    try {
      await api.deletePerson(person.id)
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not delete that photo')
    }
  }

  return (
    <div className="stack">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Your photos</h1>
        <button className="chip" onClick={signOut} title={user?.email}>Sign out</button>
      </div>

      <p className="muted" style={{ margin: 0 }}>
        Upload a full-body photo to try outfits on yourself. Nothing to mark up —
        just the photo.
      </p>

      <label className="row" style={{ gap: 8 }}>
        <input type="checkbox" checked={removeBackground} style={{ width: 'auto' }}
               onChange={(e) => setRemoveBackground(e.target.checked)} />
        <span>Remove the background</span>
      </label>

      <button className="btn btn-primary" disabled={busy} onClick={() => fileRef.current?.click()}>
        {busy ? <span className="spinner" /> : 'Add a photo'}
      </button>
      <input ref={fileRef} type="file" accept="image/*" onChange={upload} hidden />

      {error && <div className="error">{error}</div>}

      {people.length === 0 ? (
        <div className="empty">No photos yet.</div>
      ) : (
        <div className="grid">
          {people.map((p) => (
            <div key={p.id} className="card">
              {p.is_default && <span className="badge">Default</span>}
              <img className="card-img" src={api.personImageUrl(p.id)} alt={p.name}
                   style={{ objectFit: 'cover' }} />
              <div className="card-body">
                <p className="card-name">{p.name}</p>
                {p.background_removed && <p className="card-meta">Background removed</p>}
                <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}>
                  {!p.is_default && (
                    <button className="chip"
                            onClick={() => api.updatePerson(p.id, { is_default: true }).then(refresh)}>
                      Default
                    </button>
                  )}
                  <button className="chip" onClick={() => remove(p)}>Delete</button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
