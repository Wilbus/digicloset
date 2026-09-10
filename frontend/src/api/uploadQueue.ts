/**
 * Concurrent, retrying upload queue.
 *
 * Uploading and triaging deliberately overlap: a 20-photo album selection at
 * full size is ~100MB, so the bytes move in the background while the user taps
 * through the cards. XMLHttpRequest rather than fetch, because it is still the
 * only way to get real per-file progress events.
 */
import type { Item } from './types'

// More than a few parallel uploads saturates a cell link and slows every one
// of them down, including the photo the user is currently looking at.
const CONCURRENCY = 3
const MAX_ATTEMPTS = 3

/**
 * A v4 UUID that works outside a secure context.
 *
 * `crypto.randomUUID()` is only defined on HTTPS/localhost, and the expected
 * deployment here is a phone hitting the host's LAN address over plain HTTP --
 * where it is `undefined` and throws. `crypto.getRandomValues()` has no such
 * restriction, so it does the work whenever it exists.
 */
function uuid4(): string {
  const bytes = new Uint8Array(16)
  if (globalThis.crypto?.getRandomValues) {
    globalThis.crypto.getRandomValues(bytes)
  } else {
    for (let i = 0; i < 16; i += 1) bytes[i] = Math.floor(Math.random() * 256)
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40 // version 4
  bytes[8] = (bytes[8] & 0x3f) | 0x80 // variant 1
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

export type UploadState = 'queued' | 'uploading' | 'done' | 'error'

export interface Upload {
  /** Client-generated, stable across retries: the server's idempotency key. */
  key: string
  file: File
  /** Local blob URL so the triage card renders instantly, before any network. */
  previewUrl: string
  state: UploadState
  progress: number
  attempts: number
  itemId?: string
  error?: string
}

type Listener = (uploads: Upload[]) => void

export class UploadQueue {
  private uploads: Upload[] = []
  private listeners = new Set<Listener>()
  private active = 0

  subscribe(fn: Listener): () => void {
    this.listeners.add(fn)
    fn(this.snapshot())
    return () => this.listeners.delete(fn)
  }

  private emit() {
    const snap = this.snapshot()
    this.listeners.forEach((fn) => fn(snap))
  }

  snapshot(): Upload[] {
    return [...this.uploads]
  }

  add(files: File[]): Upload[] {
    const added = files.map((file) => ({
      key: uuid4(),
      file,
      previewUrl: URL.createObjectURL(file),
      state: 'queued' as UploadState,
      progress: 0,
      attempts: 0,
    }))
    this.uploads.push(...added)
    this.emit()
    this.pump()
    return added
  }

  retry(key: string) {
    const upload = this.uploads.find((u) => u.key === key)
    if (upload && upload.state === 'error') {
      upload.state = 'queued'
      upload.error = undefined
      this.emit()
      this.pump()
    }
  }

  /** Release blob URLs for finished uploads; called when triage is done. */
  clearCompleted() {
    this.uploads = this.uploads.filter((u) => {
      if (u.state === 'done') {
        URL.revokeObjectURL(u.previewUrl)
        return false
      }
      return true
    })
    this.emit()
  }

  private pump() {
    while (this.active < CONCURRENCY) {
      const next = this.uploads.find((u) => u.state === 'queued')
      if (!next) return
      this.active += 1
      void this.send(next).finally(() => {
        this.active -= 1
        this.pump()
      })
    }
  }

  private async send(upload: Upload): Promise<void> {
    upload.state = 'uploading'
    upload.attempts += 1
    this.emit()

    try {
      const item = await this.post(upload)
      upload.itemId = item.id
      upload.state = 'done'
      upload.progress = 1
    } catch (err) {
      if (upload.attempts < MAX_ATTEMPTS) {
        // Exponential backoff: a flaky cell connection usually recovers.
        await new Promise((r) => setTimeout(r, 2 ** upload.attempts * 500))
        upload.state = 'queued'
      } else {
        upload.state = 'error'
        upload.error = err instanceof Error ? err.message : 'upload failed'
      }
    }
    this.emit()
  }

  private post(upload: Upload): Promise<Item> {
    return new Promise((resolve, reject) => {
      const form = new FormData()
      form.append('file', upload.file)
      // Same key on every attempt, so a retry after a partial failure resolves
      // to the same item instead of creating a duplicate garment.
      form.append('upload_key', upload.key)

      const xhr = new XMLHttpRequest()
      xhr.open('POST', '/api/items')
      xhr.withCredentials = true

      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) {
          upload.progress = e.loaded / e.total
          this.emit()
        }
      }
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          try {
            resolve(JSON.parse(xhr.responseText))
          } catch {
            reject(new Error('malformed server response'))
          }
        } else {
          let detail = `upload failed (${xhr.status})`
          try {
            detail = JSON.parse(xhr.responseText).detail ?? detail
          } catch {
            /* keep the generic message */
          }
          reject(new Error(detail))
        }
      }
      xhr.onerror = () => reject(new Error('network error'))
      xhr.ontimeout = () => reject(new Error('upload timed out'))
      xhr.send(form)
    })
  }
}

export const uploadQueue = new UploadQueue()
