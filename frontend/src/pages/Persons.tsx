import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import { REQUIRED_ANCHORS, type Person, type Point } from '../api/types'
import AnchorEditor from '../components/AnchorEditor'
import { useSession } from '../session'

export default function Persons() {
  const { user, signOut } = useSession()
  const [people, setPeople] = useState<Person[]>([])
  const [editing, setEditing] = useState<Person | null>(null)
  const [anchors, setAnchors] = useState<Record<string, Point>>({})
  const [busy, setBusy] = useState(false)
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
    try {
      const person = await api.uploadPerson(file)
      await refresh()
      setEditing(person)
      setAnchors({})
    } finally {
      setBusy(false)
    }
  }

  async function saveAnchors() {
    if (!editing) return
    setBusy(true)
    try {
      await api.updatePerson(editing.id, { anchors })
      await refresh()
      setEditing(null)
    } finally {
      setBusy(false)
    }
  }

  async function remove(person: Person) {
    if (!confirm(`Delete ${person.name}?`)) return
    await api.deletePerson(person.id)
    await refresh()
  }

  if (editing) {
    const ready = REQUIRED_ANCHORS.every((k) => anchors[k])
    return (
      <div className="stack">
        <h1 style={{ margin: 0, fontSize: 22 }}>Mark your body points</h1>
        <p className="muted" style={{ margin: 0 }}>
          Tap where each point is. Clothes are fitted to these, so a rough
          placement is enough — you can drag to adjust.
        </p>
        <AnchorEditor
          imageUrl={api.personImageUrl(editing.id)}
          anchors={anchors}
          onChange={setAnchors}
        />
        <div className="row">
          <button className="btn btn-primary" disabled={!ready || busy} onClick={saveAnchors}>
            Save
          </button>
          <button className="btn" onClick={() => setEditing(null)}>Cancel</button>
        </div>
      </div>
    )
  }

  return (
    <div className="stack">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Your photos</h1>
        <button className="chip" onClick={signOut} title={user?.email}>Sign out</button>
      </div>

      <p className="muted" style={{ margin: 0 }}>
        Upload a full-body photo to preview outfits on yourself.
      </p>

      <button className="btn btn-primary" disabled={busy} onClick={() => fileRef.current?.click()}>
        {busy ? <span className="spinner" /> : 'Add a photo'}
      </button>
      <input ref={fileRef} type="file" accept="image/*" onChange={upload} hidden />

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
                <p className="card-meta">
                  {p.anchors ? 'Points placed' : 'Needs body points'}
                </p>
                <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}>
                  <button className="chip"
                          onClick={() => { setEditing(p); setAnchors(p.anchors ?? {}) }}>
                    {p.anchors ? 'Edit points' : 'Place points'}
                  </button>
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
