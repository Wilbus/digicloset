import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { CATEGORY_LABELS, CATEGORY_ORDER, type Category, type Item } from '../api/types'
import { uploadQueue } from '../api/uploadQueue'
import AddPhotosButton from '../components/AddPhotosButton'
import ItemCard from '../components/ItemCard'
import { useSession } from '../session'

export default function Closet() {
  const navigate = useNavigate()
  const { user, signOut } = useSession()
  const [items, setItems] = useState<Item[]>([])
  const [drafts, setDrafts] = useState(0)
  const [tab, setTab] = useState<Category | 'all'>('all')
  const [loading, setLoading] = useState(true)
  const [pickError, setPickError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // Uploads still transferring, plus slots chosen in triage that have not
  // reached the server yet.
  const [pendingUploads, setPendingUploads] = useState(0)

  const refresh = useCallback(async () => {
    const [filed, all] = await Promise.all([
      api.listItems(tab === 'all' ? {} : { category: tab }),
      api.listItems({ includeDrafts: true }),
    ])
    setItems(filed)
    setDrafts(all.filter((i) => i.status === 'draft').length)
    setLoading(false)
    return filed
  }, [tab])

  useEffect(() => { void refresh() }, [refresh])

  useEffect(
    () =>
      uploadQueue.subscribe((uploads) =>
        setPendingUploads(
          uploads.filter((u) => u.state === 'queued' || u.state === 'uploading').length +
            uploadQueue.pending(),
        ),
      ),
    [],
  )

  // Refetch whenever the outstanding count moves -- above all when it reaches
  // zero. That is the instant the last item becomes visible AND the instant the
  // poll above switches itself off, so without a fetch here the closet settles
  // on the list it happened to hold one tick earlier: empty, and never
  // corrected.
  useEffect(() => {
    void refresh()
  }, [pendingUploads, refresh])

  // Cutouts finish asynchronously; poll only while something is actually in
  // flight, then stop.
  //
  // "In flight" deliberately includes work that has not reached this list yet.
  // Arriving from triage, the first fetch can easily land before the items are
  // filed -- triage is meant to outrun the network, and background removal now
  // takes seconds -- so the list comes back empty. Keying the poll off the
  // items alone then stops it dead: an empty list has nothing 'processing',
  // and the closet sits empty until a manual reload, as if the photos had been
  // lost. So the upload queue's own outstanding work counts too.
  useEffect(() => {
    const busy = items.some((i) => i.status === 'processing') || pendingUploads > 0
    if (!busy) return
    const t = setInterval(() => void refresh(), 2000)
    return () => clearInterval(t)
  }, [items, pendingUploads, refresh])

  async function recut() {
    if (!confirm('Re-cut every item with the current background-removal model?')) return
    setNotice(null)
    try {
      const { queued, skipped } = await api.recut()
      setNotice(
        queued
          ? `Re-cutting ${queued} item${queued === 1 ? '' : 's'}…`
          : `Everything is already up to date${skipped ? ` (${skipped} checked)` : ''}.`,
      )
      await refresh()
    } catch (err) {
      setPickError(err instanceof Error ? err.message : 'Could not start re-cut')
    }
  }

  function addFiles(files: File[]) {
    try {
      uploadQueue.add(files)
      navigate('/triage')
    } catch (err) {
      // Never fail silently here: this is the app's primary action, and a
      // throw before navigate() looks exactly like the button not working.
      setPickError(err instanceof Error ? err.message : 'Could not open those photos')
    }
  }

  return (
    <div className="stack">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Closet</h1>
        <div className="row">
          {items.length > 0 && (
            <button className="chip" onClick={recut} title="Re-run background removal on every item">
              Re-cut all
            </button>
          )}
          <button className="chip" onClick={signOut} title={user?.email}>Sign out</button>
        </div>
      </div>

      <AddPhotosButton onFiles={addFiles} />

      {pickError && <div className="error">{pickError}</div>}
      {notice && <div className="banner"><span>{notice}</span></div>}

      {drafts > 0 && (
        <div className="banner">
          <span>{drafts} photo{drafts === 1 ? '' : 's'} still to sort</span>
          <button className="btn btn-primary" onClick={() => navigate('/triage')}>
            Finish sorting
          </button>
        </div>
      )}

      <div className="tabs">
        <button className={`tab ${tab === 'all' ? 'active' : ''}`} onClick={() => setTab('all')}>
          All
        </button>
        {CATEGORY_ORDER.map((c) => (
          <button key={c} className={`tab ${tab === c ? 'active' : ''}`} onClick={() => setTab(c)}>
            {CATEGORY_LABELS[c]}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="empty"><span className="spinner" style={{ margin: '0 auto' }} /></div>
      ) : items.length === 0 ? (
        <div className="empty">
          <p>Nothing here yet.</p>
          <p className="muted">Photograph a garment and it will appear cut out on white.</p>
        </div>
      ) : (
        <div className="grid">
          {items.map((item) => (
            <ItemCard key={item.id} item={item} onChanged={refresh} />
          ))}
        </div>
      )}
    </div>
  )
}
