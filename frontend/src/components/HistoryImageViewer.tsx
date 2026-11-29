import { useEffect } from 'react'
import { ImageComparison, type CompareImage } from './ImageComparison'

// A single image the focused viewer can show: a source/character/scene
// reference (original = null) or a generated result (original = the base image
// for before/after). Reuses the gallery viewer's styles so the experience is
// identical.
export interface HistoryViewerImage {
  key: string
  src: string
  label: string
  width?: number
  height?: number
  thumbnail: string
  original?: CompareImage | null
}

interface HistoryImageViewerProps {
  images: HistoryViewerImage[]
  index: number
  onIndex: (i: number) => void
  onClose: () => void
}

/**
 * Read-only focused viewer for a historical generation's images. One instance
 * stays mounted while navigation changes `index`, which keeps the selected
 * comparison mode across images (mirrors GalleryImageViewer).
 */
export function HistoryImageViewer({
  images,
  index,
  onIndex,
  onClose,
}: HistoryImageViewerProps) {
  const image = images[index]
  const canPrev = index > 0
  const canNext = index < images.length - 1
  const goPrev = () => canPrev && onIndex(index - 1)
  const goNext = () => canNext && onIndex(index + 1)

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const t = e.target as HTMLElement | null
      if (
        t &&
        (t.closest('[role="slider"]') ||
          t.tagName === 'INPUT' ||
          t.tagName === 'TEXTAREA')
      ) {
        return
      }
      if (e.key === 'ArrowLeft') goPrev()
      else if (e.key === 'ArrowRight') goNext()
      else if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [index, images.length])

  if (!image) return null

  return (
    <div className="gallery-viewer-backdrop" onClick={onClose}>
      <div className="gallery-viewer" onClick={(e) => e.stopPropagation()}>
        <div className="gallery-viewer-head">
          <span className="gallery-viewer-title">{image.label}</span>
          <span className="gallery-viewer-count">
            {index + 1} / {images.length}
          </span>
          <button className="icon-btn" onClick={onClose} aria-label="Close viewer">
            ×
          </button>
        </div>

        <ImageComparison
          original={image.original ?? null}
          generated={{
            src: image.src,
            alt: image.label,
            width: image.width,
            height: image.height,
          }}
          resultKey={image.key}
          onPrev={goPrev}
          onNext={goNext}
          canPrev={canPrev}
          canNext={canNext}
        />

        {images.length > 1 && (
          <div className="gallery-viewer-filmstrip">
            {images.map((img, i) => (
              <button
                key={img.key}
                type="button"
                className={`filmstrip-thumb ${i === index ? 'active' : ''}`}
                onClick={() => onIndex(i)}
                aria-label={`Show image ${i + 1} of ${images.length}`}
              >
                <img src={img.thumbnail} alt="" loading="lazy" />
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
