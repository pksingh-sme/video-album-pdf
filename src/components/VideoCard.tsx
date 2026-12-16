import { Star } from "lucide-react"
import { mediaUrl } from "../lib/api"
import { formatDuration } from "../lib/format"
import type { Video } from "../lib/types"

export function VideoCard({ video, onOpen }: { video: Video; onOpen: (video: Video) => void }) {
  const thumb = mediaUrl(video.thumbnail_url)
  return (
    <button
      type="button"
      aria-label={video.title}
      onClick={() => onOpen(video)}
      className="group overflow-hidden rounded-lg border border-border bg-card text-left transition hover:-translate-y-0.5 hover:border-primary/50"
    >
      <div className="relative aspect-video bg-black">
        {thumb ? (
          <img src={thumb} alt="" className="h-full w-full object-cover" />
        ) : (
          <div className="flex h-full items-center justify-center text-xs text-muted-foreground">No thumbnail</div>
        )}
        <span className="absolute bottom-2 right-2 rounded bg-black/75 px-1.5 py-0.5 text-[11px] text-white">
          {formatDuration(video.duration)}
        </span>
        {video.favorite && <Star className="absolute left-2 top-2 h-4 w-4 fill-primary text-primary" />}
        {video.missing && (
          <span className="absolute left-2 bottom-2 rounded bg-destructive px-1.5 py-0.5 text-[11px] text-white">Missing file</span>
        )}
        <span className="absolute inset-x-0 top-0 h-1" style={{ background: video.accent_color || "transparent" }} />
      </div>
      <div className="space-y-1 px-3 py-2.5">
        <div className="truncate font-medium text-foreground">{video.title}</div>
        <div className="truncate text-xs text-muted-foreground">
          {video.width && video.height ? `${video.width}×${video.height}` : "Unknown size"}
          {video.video_codec ? ` · ${video.video_codec}` : ""}
        </div>
      </div>
    </button>
  )
}
