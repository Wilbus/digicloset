import { useEffect, useState } from 'react'

/**
 * Shows a local blob preview, falling back to the server's rendering.
 *
 * Chrome and Firefox cannot decode HEIC, so a local blob URL for an iPhone
 * photo may simply fail to paint. iOS Safari -- the dominant client here --
 * renders it natively, so this degrades rather than breaks.
 */
export default function PhotoPreview({
  localUrl,
  serverUrl,
  alt,
  className,
}: {
  localUrl?: string
  serverUrl?: string
  alt: string
  className?: string
}) {
  const [src, setSrc] = useState(localUrl ?? serverUrl)

  useEffect(() => {
    setSrc(localUrl ?? serverUrl)
  }, [localUrl, serverUrl])

  if (!src) {
    return <div className={className} style={{ display: 'grid', placeItems: 'center' }}>
      <span className="spinner" />
    </div>
  }

  return (
    <img
      className={className}
      src={src}
      alt={alt}
      onError={() => {
        // The blob could not be decoded; wait for the server-side rendering.
        if (src !== serverUrl && serverUrl) setSrc(serverUrl)
      }}
    />
  )
}
