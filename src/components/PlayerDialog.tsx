import { useEffect, useState } from "react"
import { Sparkles, Star, Trash2 } from "lucide-react"
import { api, mediaUrl } from "../lib/api"
import { formatBytes, formatDuration, formatWhen } from "../lib/format"
import type { Album, Video } from "../lib/types"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Dialog, DialogContent, DialogTitle } from "./ui/dialog"
import { Input } from "./ui/input"
import { Textarea } from "./ui/textarea"

function needsBrowserCopy(video: Video): boolean {
  const ext = video.filename.split(".").pop()?.toLowerCase() ?? ""
  const picture = video.video_codec.toLowerCase()
  const audio = video.audio_codec.toLowerCase()
  if (ext === "webm" && ["vp8", "vp9", "av1"].includes(picture) && ["", "opus", "vorbis"].includes(audio)) return false
  if (["mp4", "m4v", "mov"].includes(ext) && ["h264", "avc", "avc1"].includes(picture) && ["", "aac", "mp3", "mp4a"].includes(audio)) return false
  return true
}

export function PlayerDialog({
  video,
  albums,
  onClose,
  onChanged,
}: {
  video: Video | null
  albums: Album[]
  onClose: () => void
  onChanged: (video: Video | null) => void
}) {
  const [title, setTitle] = useState("")
  const [notes, setNotes] = useState("")
  const [tagName, setTagName] = useState("")
  const [busy, setBusy] = useState("")
  const [error, setError] = useState("")
  const [confirmRemove, setConfirmRemove] = useState(false)

  useEffect(() => {
    setTitle(video?.title ?? "")
    setNotes(video?.description ?? "")
    setTagName("")
    setError("")
    setConfirmRemove(false)
    setBusy("")
  }, [video?.id])

  if (!video) return null

  const current = video
  async function run(label: string, action: () => Promise<void>) {
    setBusy(label)
    setError("")
    try {
      await action()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong")
    } finally {
      setBusy("")
    }
  }

  const stream = `${mediaUrl(`/api/videos/${current.id}/stream`)}`
  const converting = needsBrowserCopy(current)

  return (
    <Dialog open={video !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <div className="grid gap-0 md:grid-cols-[minmax(0,1.3fr)_minmax(260px,0.8fr)]">
          <div className="bg-black">
            {current.missing ? (
              <div className="flex aspect-video items-center justify-center px-6 text-center text-sm text-zinc-300">
                This file is no longer at the imported path. The library entry is still here.
              </div>
            ) : (
              <video
                key={current.id}
                className="aspect-video w-full bg-black"
                src={stream}
                controls
                autoPlay
                playsInline
                onError={() => setError("The browser could not play this movie.")}
              />
            )}
          </div>
          <div className="space-y-4 p-5">
            <DialogTitle className="pr-8">{current.title}</DialogTitle>
            {converting && (
              <p className="text-xs leading-relaxed text-muted-foreground">
                This {current.video_codec || "movie"} file is not a format the browser can play. The first play converts it to H.264. The original file stays where it is.
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              {formatDuration(current.duration)} · {current.width}×{current.height} · {formatBytes(current.size_bytes)}
              <br />
              {current.video_codec || "video"} {current.audio_codec ? ` / ${current.audio_codec}` : ""} · {formatWhen(current.taken_at || current.imported_at)}
            </p>
            <label className="block space-y-1 text-xs text-muted-foreground">
              Title
              <Input value={title} onChange={(event) => setTitle(event.target.value)} />
            </label>
            <label className="block space-y-1 text-xs text-muted-foreground">
              Notes
              <Textarea value={notes} onChange={(event) => setNotes(event.target.value)} />
            </label>
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={busy !== ""}
                onClick={() =>
                  run("save", async () => {
                    const next = await api.updateVideo(current.id, { title, description: notes })
                    onChanged(next)
                  })
                }
              >
                Save
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy !== ""}
                onClick={() =>
                  run("favorite", async () => {
                    const next = await api.updateVideo(current.id, { favorite: !current.favorite })
                    onChanged(next)
                  })
                }
              >
                <Star className={current.favorite ? "h-4 w-4 fill-primary text-primary" : "h-4 w-4"} />
                {current.favorite ? "Favorited" : "Favorite"}
              </Button>
            </div>
            <div className="space-y-2">
              <div className="text-xs uppercase tracking-wide text-muted-foreground">Tags</div>
              <div className="flex flex-wrap gap-1.5">
                {current.tags.map((tag) => (
                  <button key={tag.id} type="button" onClick={() => run("tag", async () => onChanged(await api.removeTag(current.id, tag.id)))}>
                    <Badge>{tag.name} ×</Badge>
                  </button>
                ))}
                {current.tags.length === 0 && <span className="text-xs text-muted-foreground">No tags yet</span>}
              </div>
              <form
                className="flex gap-2"
                onSubmit={(event) => {
                  event.preventDefault()
                  if (!tagName.trim()) return
                  void run("tag", async () => {
                    onChanged(await api.addTag(current.id, tagName.trim()))
                    setTagName("")
                  })
                }}
              >
                <Input value={tagName} placeholder="Add a tag" onChange={(event) => setTagName(event.target.value)} />
                <Button type="submit" size="sm" variant="outline" disabled={busy !== ""}>
                  Add
                </Button>
              </form>
            </div>
            <div className="space-y-2">
              <div className="text-xs uppercase tracking-wide text-muted-foreground">Albums</div>
              {albums.length === 0 && <p className="text-xs text-muted-foreground">Create an album in the sidebar.</p>}
              <div className="flex flex-wrap gap-1.5">
                {albums.map((album) => {
                  const included = current.album_ids.includes(album.id)
                  return (
                    <Button
                      key={album.id}
                      size="sm"
                      variant={included ? "default" : "outline"}
                      disabled={busy !== ""}
                      onClick={() =>
                        run("album", async () => {
                          if (included) await api.removeFromAlbum(album.id, current.id)
                          else await api.addToAlbum(album.id, current.id)
                          onChanged(await api.video(current.id))
                        })
                      }
                    >
                      {album.name}
                    </Button>
                  )
                })}
              </div>
            </div>
            <div className="space-y-2 rounded-md border border-border p-3">
              <div className="flex items-center gap-2 text-sm">
                <Sparkles className="h-4 w-4 text-primary" />
                Local description
              </div>
              {current.ai_description ? (
                <p className="text-sm leading-relaxed text-foreground">{current.ai_description}</p>
              ) : (
                <p className="text-xs text-muted-foreground">Uses Ollama on this computer. Nothing is uploaded.</p>
              )}
              {current.ai_mode && <p className="text-[11px] text-muted-foreground">Source: {current.ai_mode}</p>}
              <Button
                size="sm"
                variant="secondary"
                disabled={busy !== ""}
                onClick={() =>
                  run("describe", async () => {
                    await api.describe(current.id)
                    onChanged(await api.video(current.id))
                  })
                }
              >
                {busy === "describe" ? "Writing…" : "Describe"}
              </Button>
            </div>
            {current.probe_error && <p className="text-xs text-destructive">{current.probe_error}</p>}
            <p className="break-all text-[11px] text-muted-foreground">{current.path}</p>
            {error && <p className="text-sm text-destructive">{error}</p>}
            {confirmRemove ? (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-muted-foreground">The video file stays on disk.</span>
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={busy !== ""}
                  onClick={() =>
                    run("remove", async () => {
                      await api.removeVideo(current.id)
                      onChanged(null)
                      onClose()
                    })
                  }
                >
                  Confirm remove
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(false)}>
                  Cancel
                </Button>
              </div>
            ) : (
              <Button size="sm" variant="ghost" onClick={() => setConfirmRemove(true)}>
                <Trash2 className="h-4 w-4" />
                Remove from library
              </Button>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
