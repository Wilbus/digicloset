import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { CATEGORY_LABELS, CATEGORY_ORDER, type Category, type Item } from '../api/types'
import { uploadQueue, type Upload } from '../api/uploadQueue'
import PhotoPreview from '../components/PhotoPreview'

/** One photo awaiting a slot and a name. */
interface Card {
  key: string
  /** True when the card is a draft the server already knows -- then key IS the item id. */
  fromServer?: boolean
  itemId?: string
  localUrl?: string
  serverUrl?: string
  suggestedName: string
  failed?: boolean
}

/** What the user chose, held locally so a tap never waits on the network. */
interface Decision {
  category: Category
  name?: string
}

export default function Triage() {
  const navigate = useNavigate()
  const [uploads, setUploads] = useState<Upload[]>([])
  const [drafts, setDrafts] = useState<Item[]>([])
  const [decisions, setDecisions] = useState<Record<string, Decision>>({})
  const [index, setIndex] = useState(0)
  const [nameDraft, setNameDraft] = useState('')
  const [gridMode, setGridMode] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())

  useEffect(() => uploadQueue.subscribe(setUploads), [])

  // Drafts left by a previous session (a tab closed mid-triage) resume here.
  useEffect(() => {
    api
      .listItems({ includeDrafts: true })
      .then((items) => setDrafts(items.filter((i) => i.status === 'draft')))
      .catch(() => undefined)
  }, [])

  const allCards: Card[] = useMemo(() => {
    const fromUploads = uploads
      .filter((u) => u.state !== 'error')
      .map((u) => ({
        key: u.key,
        fromServer: false,
        itemId: u.itemId,
        localUrl: u.previewUrl,
        serverUrl: u.itemId ? api.imageUrl(u.itemId, 'white') : undefined,
        suggestedName: '',
      }))

    const seen = new Set(fromUploads.map((c) => c.itemId).filter(Boolean))
    const fromServer = drafts
      .filter((d) => !seen.has(d.id))
      .map((d) => ({
        key: d.id,
        fromServer: true,
        itemId: d.id,
        // A draft whose cutout failed still has its original to show.
        serverUrl: api.imageUrl(d.id, d.error ? 'original' : 'white'),
        suggestedName: d.name ?? '',
        failed: Boolean(d.error),
      }))

    return [...fromUploads, ...fromServer]
  }, [uploads, drafts])

  const cards = useMemo(
    () => allCards.filter((c) => !decisions[c.key]),
    [allCards, decisions],
  )



  const current = cards[Math.min(index, Math.max(0, cards.length - 1))]

  const decide = useCallback(
    (category: Category, name?: string) => {
      // The target is resolved inside the updater, against the freshest
      // decisions -- never against a `current` captured at render time. Two
      // taps landing before React re-renders would otherwise both resolve to
      // the same photo: the first assignment is overwritten and the second
      // photo is never filed at all. Tapping through a batch quickly is the
      // whole point of this screen, so that has to hold under a fast thumb.
      setDecisions((prev) => {
        const target = allCards.find((c) => !prev[c.key])
        if (!target) return prev
        const decision = { category, name: name?.trim() || undefined }
        // Handed to the upload queue rather than filed from here: this page is
        // allowed to unmount before a slow upload returns its id.
        if (target.fromServer) uploadQueue.decideExisting(target.key, decision)
        else uploadQueue.decide(target.key, decision)
        return { ...prev, [target.key]: decision }
      })
      setNameDraft('')
      setIndex(0) // cards shrink as they are decided; stay at the front
    },
    [allCards],
  )

  const totalUploaded = uploads.filter((u) => u.state === 'done').length
  const failedUploads = uploads.filter((u) => u.state === 'error')

  function finish() {
    uploadQueue.clearCompleted()
    navigate('/')
  }

  // --- bulk mode -----------------------------------------------------------

  function assignSelected(category: Category) {
    const next: Record<string, Decision> = {}
    selected.forEach((key) => {
      next[key] = { category }
      const card = allCards.find((c) => c.key === key)
      if (card?.fromServer) uploadQueue.decideExisting(key, { category })
      else uploadQueue.decide(key, { category })
    })
    setDecisions((prev) => ({ ...prev, ...next }))
    setSelected(new Set())
  }

  if (!cards.length) {
    return (
      <div className="stack">
        <h2>All sorted</h2>
        <p className="muted">
          {totalUploaded > 0
            ? `${totalUploaded} photo${totalUploaded === 1 ? '' : 's'} filed.`
            : 'Nothing left to sort.'}
        </p>
        {failedUploads.length > 0 && (
          <div className="error">
            {failedUploads.length} upload{failedUploads.length === 1 ? '' : 's'} failed.
            <button className="chip" style={{ marginLeft: 10 }}
                    onClick={() => failedUploads.forEach((u) => uploadQueue.retry(u.key))}>
              Retry
            </button>
          </div>
        )}
        <button className="btn btn-primary btn-block" onClick={finish}>Go to closet</button>
      </div>
    )
  }

  return (
    <div className="triage">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <strong>{cards.length} to sort</strong>
        <button className="chip" onClick={() => { setGridMode(!gridMode); setSelected(new Set()) }}>
          {gridMode ? 'One at a time' : 'Select many'}
        </button>
      </div>

      <UploadProgress uploads={uploads} />

      {gridMode ? (
        <>
          <div className="grid">
            {cards.map((card) => (
              <button
                key={card.key}
                className={`card ${selected.has(card.key) ? 'selected' : ''}`}
                onClick={() => {
                  const next = new Set(selected)
                  next.has(card.key) ? next.delete(card.key) : next.add(card.key)
                  setSelected(next)
                }}
              >
                <PhotoPreview className="card-img" localUrl={card.localUrl}
                              serverUrl={card.serverUrl} alt="" />
              </button>
            ))}
          </div>
          <div className="stack">
            <span className="muted">
              {selected.size ? `Set all ${selected.size} to…` : 'Tap photos to select'}
            </span>
            <div className="slot-buttons">
              {CATEGORY_ORDER.map((c) => (
                <button key={c} className="btn" disabled={!selected.size}
                        onClick={() => assignSelected(c)}>
                  {CATEGORY_LABELS[c]}
                </button>
              ))}
            </div>
          </div>
        </>
      ) : (
        <>
          <PhotoPreview
            className="triage-photo"
            localUrl={current.localUrl}
            serverUrl={current.serverUrl}
            alt="Photo awaiting a category"
          />

          {current.failed && (
            <div className="error">
              Background removal failed for this photo. You can still file it and retry later.
            </div>
          )}

          {/* Always visible and always editable: naming is the user's, the
              suggestion is only a convenience. */}
          <input
            value={nameDraft}
            onChange={(e) => setNameDraft(e.target.value)}
            placeholder={current.suggestedName || 'Name (optional)'}
            aria-label="Item name"
            enterKeyHint="done"
            autoCapitalize="words"
          />

          <div className="stack">
            <span className="muted">Pick a slot — one tap files it and moves on.</span>
            <div className="slot-buttons">
              {CATEGORY_ORDER.map((c) => (
                <button key={c} className="btn" onClick={() => decide(c, nameDraft)}>
                  {CATEGORY_LABELS[c]}
                </button>
              ))}
            </div>
          </div>
        </>
      )}

      <button className="btn" onClick={finish}>Finish later</button>
    </div>
  )
}

function UploadProgress({ uploads }: { uploads: Upload[] }) {
  const inFlight = uploads.filter((u) => u.state === 'uploading' || u.state === 'queued')
  if (!inFlight.length) return null
  const done = uploads.filter((u) => u.state === 'done').length
  const total = uploads.length
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="progress">
        <div style={{ width: `${(done / Math.max(1, total)) * 100}%` }} />
      </div>
      <span className="muted" style={{ fontSize: 13 }}>
        {done} of {total} uploaded — keep sorting, this continues in the background
      </span>
    </div>
  )
}
