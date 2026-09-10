import { useRef } from 'react'

/**
 * The primary action. Offers the two ways photos actually arrive from a phone:
 * straight from the camera, or as a bulk selection from the album.
 */
export default function AddPhotosButton({ onFiles }: { onFiles: (files: File[]) => void }) {
  const cameraRef = useRef<HTMLInputElement>(null)
  const albumRef = useRef<HTMLInputElement>(null)

  function handle(e: React.ChangeEvent<HTMLInputElement>) {
    const files = Array.from(e.target.files ?? [])
    if (files.length) onFiles(files)
    // Reset so picking the same file twice still fires a change event.
    e.target.value = ''
  }

  return (
    <div className="row">
      <button className="btn btn-primary" onClick={() => cameraRef.current?.click()}>
        Take photo
      </button>
      <button className="btn" onClick={() => albumRef.current?.click()}>
        Choose photos
      </button>

      {/* capture= opens the camera directly rather than the file browser. */}
      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        onChange={handle}
        hidden
      />
      {/* multiple= is how a whole batch comes off the camera roll at once. */}
      <input ref={albumRef} type="file" accept="image/*" multiple onChange={handle} hidden />
    </div>
  )
}
