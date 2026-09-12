import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError, api } from '../api/client'
import type { Outfit, TryOnJob } from '../api/types'

/** Saved outfits, newest edit first (the API already orders them that way). */
export default function Outfits() {
  const navigate = useNavigate()
  const [outfits, setOutfits] = useState<Outfit[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const [draftName, setDraftName] = useState('')
  const [broken, setBroken] = useState<Set<string>>(new Set())
  const [tryOnReady, setTryOnReady] = useState<boolean | null>(null)

  // Whether any try-on provider is configured. Null while unknown, so the
  // button is never briefly enabled and then taken away.
  useEffect(() => {
    void api
      .health()
      .then((h) => setTryOnReady(h.tryon_providers.length > 0))
      .catch(() => setTryOnReady(false))
  }, [])

  async function refresh() {
    setOutfits(await api.listOutfits())
  }

  useEffect(() => {
    void refresh()
      .catch((err) => setError(err instanceof ApiError ? err.message : 'Could not load outfits'))
      .finally(() => setLoading(false))
  }, [])

  async function rename(outfit: Outfit) {
    const name = draftName.trim()
    setRenaming(null)
    if (!name || name === outfit.name) return
    try {
      // PUT is a full replace and `items` defaults to empty server-side, so a
      // name-only body would quietly empty the outfit. Resend what we hold --
      // it round-trips every transform, including ones the builder cannot edit.
      await api.updateOutfit(outfit.id, {
        name,
        person_photo_id: outfit.person_photo_id,
        items: outfit.items,
      })
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not rename this outfit')
    }
  }

  async function remove(outfit: Outfit) {
    if (!confirm(`Delete "${outfit.name}"? This cannot be undone.`)) return
    try {
      await api.deleteOutfit(outfit.id)
      await refresh()
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not delete this outfit')
    }
  }

  if (loading) {
    return <div className="empty"><span className="spinner" style={{ margin: '0 auto' }} /></div>
  }

  return (
    <div className="stack">
      <h1 style={{ margin: 0, fontSize: 22 }}>Saved outfits</h1>

      {error && <div className="error">{error}</div>}

      {outfits.length === 0 ? (
        <div className="stack">
          <div className="empty">Nothing saved yet.</div>
          <button className="btn btn-primary" onClick={() => navigate('/build')}>
            Build an outfit
          </button>
        </div>
      ) : (
        <div className="grid">
          {outfits.map((o) =>
            renaming === o.id ? (
              <div key={o.id} className="card">
                <div className="card-body stack" style={{ gap: 10 }}>
                  <input
                    value={draftName}
                    onChange={(e) => setDraftName(e.target.value)}
                    aria-label="Outfit name"
                    autoFocus
                    enterKeyHint="done"
                    onKeyDown={(e) => { if (e.key === 'Enter') void rename(o) }}
                  />
                  <div className="row">
                    <button className="btn btn-primary" onClick={() => void rename(o)}>Save</button>
                    <button className="btn" onClick={() => setRenaming(null)}>Cancel</button>
                  </div>
                </div>
              </div>
            ) : (
              <div key={o.id} className="card">
                <OutfitThumb
                  outfit={o}
                  broken={broken.has(o.id)}
                  onBroken={() => setBroken((prev) => new Set(prev).add(o.id))}
                />
                <div className="card-body">
                  <p className="card-name">{o.name}</p>
                  <p className="card-meta">
                    {o.items.length} {o.items.length === 1 ? 'piece' : 'pieces'}
                    {' · '}
                    {new Date(o.updated_at).toLocaleDateString()}
                  </p>
                  <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}>
                    <TryOnButton outfit={o} ready={tryOnReady} />
                    <button className="chip" onClick={() => navigate(`/build?outfit=${o.id}`)}>
                      Edit
                    </button>
                    <button
                      className="chip"
                      onClick={() => { setRenaming(o.id); setDraftName(o.name) }}
                    >
                      Rename
                    </button>
                    <button className="chip" onClick={() => void remove(o)}>Delete</button>
                  </div>
                </div>
              </div>
            ),
          )}
        </div>
      )}
    </div>
  )
}

/**
 * The card's picture, and a tap target for the full-size one.
 *
 * An <img> onError reports no status code, so a card that cannot render shows a
 * neutral tile -- tapping it fetches through ApiError, which is where the actual
 * reason can be shown.
 */
function OutfitThumb({
  outfit,
  broken,
  onBroken,
}: {
  outfit: Outfit
  broken: boolean
  onBroken: () => void
}) {
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const blob = useRef<string | null>(null)

  // An outfit with nothing in it renders a blank canvas: say so instead of
  // asking the server to paint white.
  const empty = outfit.items.length === 0

  function close() {
    setOpen(false)
    setUrl(null)
    setError(null)
    if (blob.current) URL.revokeObjectURL(blob.current)
    blob.current = null
  }

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  async function show() {
    if (empty) return
    setOpen(true)
    try {
      const next = await api.outfitRender(outfit.id, 'full')
      blob.current = next
      setUrl(next)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not render this outfit')
    }
  }

  return (
    <>
      {empty || broken ? (
        <div
          className="card-img empty"
          style={{ display: 'grid', placeItems: 'center', padding: 0, fontSize: 13 }}
        >
          {empty ? 'Empty outfit' : 'Preview unavailable'}
        </div>
      ) : (
        <img
          className="card-img"
          src={api.outfitRenderUrl(outfit.id, 'thumb')}
          alt={outfit.name}
          loading="lazy"
          onError={onBroken}
          onClick={() => void show()}
          style={{ cursor: 'zoom-in' }}
        />
      )}

      {open && (
        <div className="lightbox" role="dialog" aria-label={outfit.name} onClick={close}>
          <div className="lightbox-inner" onClick={(e) => e.stopPropagation()}>
            {error ? (
              <div className="error">{error}</div>
            ) : url ? (
              <img src={url} alt={outfit.name} />
            ) : (
              <span className="spinner" />
            )}
            {/* A phone has no Escape key, so the way out has to be visible. */}
            <button className="btn" onClick={close}>Close</button>
          </div>
        </div>
      )}
    </>
  )
}

/**
 * Generating this outfit onto a photo of the wearer.
 *
 * A job, not a request: every provider is a network call of ten seconds to a
 * minute. The result is cached against the outfit, so this is a wait you pay
 * once and never again unless the outfit changes.
 */
function TryOnButton({ outfit, ready }: { outfit: Outfit; ready: boolean | null }) {
  const [job, setJob] = useState<TryOnJob | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [open, setOpen] = useState(false)

  const running = job?.status === 'queued' || job?.status === 'running'

  // Poll while it runs, and stop the moment it is terminal.
  useEffect(() => {
    if (!running || !job) return
    const started = Date.now()
    const tick = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 1000)
    const poll = setInterval(() => {
      void api
        .tryOnJob(job.signature)
        .then(setJob)
        .catch((err) => setError(err instanceof ApiError ? err.message : 'Lost track of that'))
    }, 2000)
    return () => {
      clearInterval(tick)
      clearInterval(poll)
    }
  }, [running, job])

  async function run(seed?: number) {
    setError(null)
    setElapsed(0)
    try {
      const started = await api.startTryOn(outfit.id, seed === undefined ? {} : { seed })
      setJob(started)
      if (started.status === 'done') setOpen(true)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not start that')
    }
  }

  useEffect(() => {
    if (job?.status === 'done') setOpen(true)
  }, [job?.status])

  if (ready === false) {
    return (
      <button className="chip" disabled title="Virtual try-on isn't set up yet">
        On me
      </button>
    )
  }

  return (
    <>
      <button className="chip" disabled={running || ready === null} onClick={() => void run()}>
        {running ? `Generating… ${elapsed}s` : 'On me'}
      </button>

      {job?.status === 'failed' && (
        <button className="chip" onClick={() => void run()}>Retry</button>
      )}

      {/* Visible, not a title attribute: a phone cannot hover, so a tooltip
          here is the same as saying nothing. The provider's own sentence is
          usually the actionable part ("no credits remaining"), so show it. */}
      {(error || job?.status === 'failed') && (
        <div className="error" style={{ width: '100%', marginTop: 8, fontSize: 13 }}>
          {error ?? job?.error ?? "That didn't work."}
        </div>
      )}

      {open && job?.status === 'done' && (
        <div className="lightbox" role="dialog" aria-label={`${outfit.name} on you`}
             onClick={() => setOpen(false)}>
          <div className="lightbox-inner" onClick={(e) => e.stopPropagation()}>
            <img src={api.tryOnImageUrl(job.signature)} alt={`${outfit.name} on you`} />
            {job.skipped.length > 0 && (
              <p className="card-meta">
                {job.provider} could not wear: {job.skipped.join(', ')}
              </p>
            )}
            <div className="row">
              <button className="btn" onClick={() => void run(job.seed + 1)}>Try again</button>
              <button className="btn" onClick={() => setOpen(false)}>Close</button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
