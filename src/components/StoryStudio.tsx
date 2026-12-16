import { useEffect, useMemo, useRef, useState } from "react"
import { BookOpen, ChevronDown, ChevronUp, Loader2, Star } from "lucide-react"
import { API_ORIGIN, api, mediaUrl } from "../lib/api"
import { formatDuration, formatWhen } from "../lib/format"
import type { Job, Moment, Storybook, StoryExport, Video } from "../lib/types"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Input } from "./ui/input"
import { Textarea } from "./ui/textarea"

const TEMPLATES = [
  { id: "cinematic", name: "Cinematic Story", blurb: "Dark pages, large frames, quiet type.", paper: "#141210", ink: "#f3eadf" },
  { id: "travel", name: "Travel Journal", blurb: "Warm paper, a date line, and room for a caption.", paper: "#f3ecdf", ink: "#2a2118" },
  { id: "minimal", name: "Minimal Photo Book", blurb: "White space and one photograph at a time.", paper: "#ffffff", ink: "#1c1c1c" },
  { id: "contact", name: "Contact Sheet", blurb: "Several frames on a page, with times.", paper: "#f7f7f5", ink: "#1c1c1c" },
]

const REASONS: Record<string, string> = {
  representative: "Representative",
  scene_change: "Scene change",
  clearer_frame: "Clearer frame",
  balanced_exposure: "Usable exposure",
}

function adoptCaptions(current: Storybook | null, next: Storybook): Storybook {
  if (!current || current.id !== next.id) return next
  return {
    ...next,
    moments: next.moments.map((item) => {
      const previous = current.moments.find((moment) => moment.id === item.id)
      if (!previous) return item
      return {
        ...item,
        caption: previous.caption ? previous.caption : item.caption,
        essay_title: previous.story_locked ? previous.essay_title : item.essay_title,
        essay_body: previous.story_locked ? previous.essay_body : item.essay_body,
      }
    }),
  }
}

export function StoryStudio() {
  const [videos, setVideos] = useState<Video[]>([])
  const [projects, setProjects] = useState<Storybook[]>([])
  const [book, setBook] = useState<Storybook | null>(null)
  const [videoId, setVideoId] = useState<number | "">("")
  const [videoQuery, setVideoQuery] = useState("")
  const [title, setTitle] = useState("")
  const [profile, setProfile] = useState("balanced")
  const [count, setCount] = useState(8)
  const [job, setJob] = useState<Job | null>(null)
  const [exportFile, setExportFile] = useState<StoryExport | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState("")
  const player = useRef<HTMLVideoElement | null>(null)
  const captionEpoch = useRef<Record<number, number>>({})
  const suggestAfterAnalysis = useRef(false)

  async function refreshProjects(selectId?: number) {
    const list = await api.storybooks()
    setProjects(list)
    if (selectId) {
      const found = list.find((item) => item.id === selectId)
      if (found) setBook(found)
    }
  }

  useEffect(() => {
    void refreshProjects().catch((err: Error) => setError(err.message))
  }, [])

  useEffect(() => {
    const timer = window.setTimeout(() => {
      void api
        .videos({ q: videoQuery.trim(), limit: 30 })
        .then((page) => setVideos(page.items))
        .catch((err: Error) => setError(err.message))
    }, 200)
    return () => window.clearTimeout(timer)
  }, [videoQuery])

  useEffect(() => {
    if (!job || job.status === "done" || job.status === "error" || job.status === "cancelled") return
    const timer = window.setInterval(() => {
      void api.job(job.id).then((next) => {
        setJob(next)
        if (next.status === "done" || next.status === "error" || next.status === "cancelled") {
          const suggest = next.kind === "analyze" && next.status === "done" && suggestAfterAnalysis.current
          if (next.kind === "analyze") suggestAfterAnalysis.current = false
          if (book) {
            void api
              .storybook(book.id)
              .then(async (fresh) => {
                setBook((current) => adoptCaptions(current, fresh))
                if (!suggest || fresh.narrative) return
                suggestAfterAnalysis.current = false
                const chosen = fresh.moments.filter((moment) => moment.selected)
                if (chosen.length === 0) return
                setJob(await api.suggestBookDetails(fresh.id, chosen.some((moment) => !moment.reading)))
              })
              .catch((err: Error) => setError(err.message))
          }
          void refreshProjects()
        }
      })
    }, 400)
    return () => window.clearInterval(timer)
  }, [job?.id, job?.status, book?.id])

  const selected = useMemo(() => (book ? book.moments.filter((moment) => moment.selected).sort((a, b) => a.position - b.position) : []), [book])
  const paper = TEMPLATES.find((item) => item.id === book?.template) ?? TEMPLATES[0]
  const video = videos.find((item) => item.id === book?.video_id)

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

  function seek(moment: Moment) {
    const node = player.current
    if (!node) return
    node.currentTime = moment.timestamp
    void node.play().catch(() => undefined)
  }

  return (
    <main className="min-w-0 flex-1">
      <header className="border-b border-border px-6 py-5">
        <div className="flex items-center gap-2 text-primary">
          <BookOpen className="h-4 w-4" />
          <span className="text-xs uppercase tracking-[0.2em]">Storybook studio</span>
        </div>
        <h1 className="mt-1 font-serif text-3xl">Make a photo story from a video</h1>
        <p className="mt-2 max-w-2xl text-sm text-muted-foreground">
          The studio keeps one frame every 2 seconds, and never more than 100, then drops near-duplicates. A clear picture is not treated as proof that an event happened.
        </p>
      </header>
      <div className="grid gap-6 px-6 py-5 xl:grid-cols-[minmax(0,1.15fr)_minmax(320px,0.85fr)]">
        <section className="space-y-5">
          <form
            className="grid gap-3 rounded-xl border border-border bg-card p-4 md:grid-cols-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (videoId === "") return
              void run("create", async () => {
                const created = await api.createStorybook({
                  video_id: Number(videoId),
                  title: title || videos.find((item) => item.id === videoId)?.title || "Untitled story",
                  profile,
                  highlight_count: count,
                })
                const started = await api.analyzeStorybook(created.id)
                suggestAfterAnalysis.current = true
                setBook(created)
                setJob(started)
                setExportFile(null)
                await refreshProjects(created.id)
              })
            }}
          >
            <label className="space-y-1 text-xs text-muted-foreground">
              Find a video
              <Input value={videoQuery} placeholder="Search titles" onChange={(event) => setVideoQuery(event.target.value)} />
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Video
              <select
                className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm text-foreground"
                value={videoId}
                onChange={(event) => setVideoId(event.target.value ? Number(event.target.value) : "")}
              >
                <option value="">Choose from the matches</option>
                {videos.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Story title
              <Input value={title} placeholder="Optional title" onChange={(event) => setTitle(event.target.value)} />
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Analysis
              <select className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm" value={profile} onChange={(event) => setProfile(event.target.value)}>
                <option value="quick">Quick — fewer scene marks</option>
                <option value="balanced">Balanced</option>
                <option value="detailed">Detailed — more scene marks</option>
              </select>
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Highlights
              <Input type="number" min={1} max={40} value={count} onChange={(event) => setCount(Math.max(1, Math.min(40, Number(event.target.value) || 1)))} />
              <span className="flex gap-1 pt-1">
                {[6, 10, 15, 20].map((value) => (
                  <button key={value} type="button" className="rounded border border-border px-2 py-0.5" onClick={() => setCount(value)}>
                    {value}
                  </button>
                ))}
              </span>
            </label>
            <div className="md:col-span-2">
              <Button type="submit" disabled={videoId === "" || busy !== "" || job?.status === "running"}>
                {busy === "create" ? "Starting…" : "Analyze and open"}
              </Button>
            </div>
          </form>

          {projects.length > 0 && (
            <div className="flex gap-2 overflow-x-auto pb-1">
              {projects.map((project) => (
                <button
                  key={project.id}
                  type="button"
                  onClick={() => {
                    setBook(project)
                    setExportFile(null)
                  }}
                  className={`shrink-0 rounded-full border px-3 py-1 text-sm ${book?.id === project.id ? "border-primary text-primary" : "border-border text-muted-foreground"}`}
                >
                  {project.title}
                </button>
              ))}
            </div>
          )}

          {job && (
            <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
              <span>{job.message || job.status}</span>
              {job.status === "running" && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    void api.cancelJob(job.id).then(setJob).catch((err: Error) => setError(err.message))
                  }}
                >
                  Cancel
                </Button>
              )}
            </div>
          )}
          {error && <p className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

          {book && (
            <>
              <div className="overflow-hidden rounded-xl border border-border bg-black">
                {book.video_missing ? (
                  <p className="px-4 py-10 text-sm text-zinc-300">The original file is no longer at its imported path.</p>
                ) : (
                  <video ref={player} className="aspect-video w-full" controls src={`${API_ORIGIN}/api/videos/${book.video_id}/stream`} />
                )}
              </div>
              <div className="relative h-8">
                <div className="absolute inset-x-0 top-3 h-px bg-border" />
                {book.moments.map((moment) => (
                  <button
                    key={moment.id}
                    type="button"
                    title={formatDuration(moment.timestamp)}
                    onClick={() => seek(moment)}
                    className={`absolute top-1.5 h-3 w-3 -translate-x-1/2 rounded-full border ${moment.selected ? "border-primary bg-primary" : "border-muted-foreground bg-background"}`}
                    style={{ left: `${book.duration > 0 ? (moment.timestamp / book.duration) * 100 : 0}%` }}
                  />
                ))}
              </div>
              <p className="text-sm text-muted-foreground">{book.analysis_note}</p>
              <div className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3">
                {book.moments.map((moment) => (
                  <article key={moment.id} className={`overflow-hidden rounded-lg border ${moment.selected ? "border-primary" : "border-border opacity-70"}`}>
                    <button type="button" className="block w-full" onClick={() => seek(moment)}>
                      <img src={mediaUrl(moment.image_url) || ""} alt="" className="aspect-video w-full object-cover" />
                    </button>
                    <div className="space-y-2 p-2">
                      <div className="flex items-center justify-between text-xs text-muted-foreground">
                        <span>{formatDuration(moment.timestamp)}</span>
                        <span>Scene {moment.scene_index + 1}</span>
                      </div>
                      {moment.reading && (
                        <p className="text-[11px] leading-snug text-muted-foreground">
                          {moment.reading.source === "vision" ? "Vision" : "Measured"} · {moment.reading.summary}
                        </p>
                      )}
                      <div className="flex flex-wrap gap-1">
                        {moment.reasons.map((reason) => (
                          <Badge key={reason}>{REASONS[reason] || reason}</Badge>
                        ))}
                        {moment.group_size > 1 && <Badge>{moment.group_size} similar, 1 kept</Badge>}
                        {moment.is_cover && <Badge>Cover</Badge>}
                      </div>
                      {moment.selected && (
                        <>
                          <Input
                            className="h-8 text-xs"
                            value={moment.essay_title}
                            placeholder="Photograph title"
                            onChange={(event) =>
                              setBook({
                                ...book,
                                moments: book.moments.map((item) => (item.id === moment.id ? { ...item, essay_title: event.target.value } : item)),
                              })
                            }
                            onBlur={(event) =>
                              void api
                                .updateMoment(moment.id, { essay_title: event.target.value })
                                .then((next) => setBook((current) => adoptCaptions(current, next)))
                                .catch((err: Error) => setError(err.message))
                            }
                          />
                          <Textarea
                            className="min-h-24 text-xs"
                            value={moment.essay_body}
                            placeholder="The story of this photograph"
                            onChange={(event) =>
                              setBook({
                                ...book,
                                moments: book.moments.map((item) => (item.id === moment.id ? { ...item, essay_body: event.target.value } : item)),
                              })
                            }
                            onBlur={(event) =>
                              void api
                                .updateMoment(moment.id, { essay_body: event.target.value })
                                .then((next) => setBook((current) => adoptCaptions(current, next)))
                                .catch((err: Error) => setError(err.message))
                            }
                          />
                        </>
                      )}
                      <Textarea
                        className="min-h-16 text-xs"
                        value={moment.caption}
                        placeholder={moment.scene_change ? "Scene change" : "Representative frame"}
                        onChange={(event) => {
                          const caption = event.target.value
                          const epoch = (captionEpoch.current[moment.id] || 0) + 1
                          captionEpoch.current[moment.id] = epoch
                          setBook({ ...book, moments: book.moments.map((item) => (item.id === moment.id ? { ...item, caption } : item)) })
                          void api
                            .updateMoment(moment.id, { caption })
                            .then((next) => {
                              if (captionEpoch.current[moment.id] !== epoch) return
                              setBook((current) => adoptCaptions(current, next))
                            })
                            .catch((err: Error) => setError(err.message))
                        }}
                      />
                      <div className="flex flex-wrap gap-1">
                        <Button size="sm" variant="ghost" disabled={busy !== ""} onClick={() => void run("reread", async () => setBook(await api.rereadMoment(moment.id)))}>
                          Retry vision
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={busy !== "" || moment.story_locked}
                          onClick={() =>
                            void run("rewrite", async () => {
                              setJob(await api.rewriteStory(book.id, { moment_id: moment.id }))
                            })
                          }
                        >
                          Rewrite
                        </Button>
                        {moment.story_locked && (
                          <Button size="sm" variant="ghost" disabled={busy !== ""} onClick={() => void run("unlock", async () => setBook(await api.updateMoment(moment.id, { story_locked: false })))}>
                            Unlock
                          </Button>
                        )}
                        <Button size="sm" variant="outline" disabled={busy !== ""} onClick={() => void run("moment", async () => setBook(await api.updateMoment(moment.id, { selected: !moment.selected })))}>
                          {moment.selected ? "Remove" : "Add"}
                        </Button>
                        <Button size="sm" variant="ghost" disabled={busy !== ""} onClick={() => void run("cover", async () => setBook(await api.updateMoment(moment.id, { is_cover: true })))}>
                          <Star className={moment.is_cover ? "h-3.5 w-3.5 fill-primary text-primary" : "h-3.5 w-3.5"} />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label="Move earlier"
                          onClick={() => void move(book, moment.id, -1, setBook, setError)}
                        >
                          <ChevronUp className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label="Move later"
                          onClick={() => void move(book, moment.id, 1, setBook, setError)}
                        >
                          <ChevronDown className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
              {book.moments.length === 0 && book.status !== "analyzing" && job?.status !== "running" && (
                <p className="text-sm text-muted-foreground">This story has no frames yet. Analyze it to build the sequence.</p>
              )}
              {(book.status === "analyzing" || job?.status === "running") && (
                <p className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin" /> {job?.message || "Working"}
                </p>
              )}
            </>
          )}
        </section>

        <aside className="space-y-4">
          {book && (
            <>
              <div className={`space-y-3 rounded-xl border bg-card p-4 ${book.details_state === "review" ? "border-primary" : "border-border"}`}>
                <div className="space-y-1">
                  <p className="text-sm font-medium">Review the book details</p>
                  <p className="text-xs leading-relaxed text-muted-foreground">
                    After the frames have been read, the writer suggests a title, subtitle, introduction, and closing from those notes. It does not look at the pictures again. Edit any field, regenerate the ones that are not locked, then use these details before writing the story.
                  </p>
                  {book.details_note && <p className="text-xs leading-relaxed">{book.details_note}</p>}
                  {book.details_state === "approved" && <p className="text-xs text-muted-foreground">These four details are locked, so the story keeps them.</p>}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy !== "" || job?.status === "running" || selected.length === 0}
                    onClick={() =>
                      void run("details", async () => {
                        const needsRead = selected.some((moment) => !moment.reading)
                        setJob(await api.suggestBookDetails(book.id, needsRead))
                      })
                    }
                  >
                    {busy === "details" ? "Starting…" : book.details_state ? "Regenerate details" : "Suggest book details"}
                  </Button>
                  <Button
                    size="sm"
                    disabled={busy !== "" || job?.status === "running" || !book.title.trim()}
                    onClick={() =>
                      void run("approve", async () => {
                        const next = await api.approveBookDetails(book.id)
                        setBook((current) => adoptCaptions(current, next))
                      })
                    }
                  >
                    Use these details
                  </Button>
                </div>
                <div className="flex flex-wrap gap-2">
                  {book.title_locked && (
                    <Button size="sm" variant="ghost" onClick={() => void api.updateStorybook(book.id, { title_locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                      Unlock title
                    </Button>
                  )}
                  {book.subtitle_locked && (
                    <Button size="sm" variant="ghost" onClick={() => void api.updateStorybook(book.id, { subtitle_locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                      Unlock subtitle
                    </Button>
                  )}
                  {book.intro_locked && (
                    <Button size="sm" variant="ghost" onClick={() => void api.updateStorybook(book.id, { intro_locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                      Unlock introduction
                    </Button>
                  )}
                  {book.closing_locked && (
                    <Button size="sm" variant="ghost" onClick={() => void api.updateStorybook(book.id, { closing_locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                      Unlock closing
                    </Button>
                  )}
                </div>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Title
                  <Input
                    value={book.title}
                    onChange={(event) => setBook({ ...book, title: event.target.value })}
                    onBlur={(event) =>
                      void api
                        .updateStorybook(book.id, { title: event.target.value })
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }
                  />
                </label>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Subtitle
                  <Input
                    value={book.subtitle}
                    onChange={(event) => setBook({ ...book, subtitle: event.target.value })}
                    onBlur={(event) =>
                      void api
                        .updateStorybook(book.id, { subtitle: event.target.value })
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }
                  />
                </label>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Introduction
                  <Textarea
                    value={book.description}
                    placeholder="A line about this story. Leave it blank for a plain note about how the frames were chosen."
                    onChange={(event) => setBook({ ...book, description: event.target.value })}
                    onBlur={(event) =>
                      void api
                        .updateStorybook(book.id, { description: event.target.value })
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }
                  />
                </label>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Closing
                  <Textarea
                    value={book.closing}
                    placeholder="The last note of the book"
                    onChange={(event) => setBook({ ...book, closing: event.target.value })}
                    onBlur={(event) =>
                      void api
                        .updateStorybook(book.id, { closing: event.target.value })
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }
                  />
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Style
                    <select
                      className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm"
                      value={book.writing_style || "essay"}
                      onChange={(event) =>
                        void api.updateStorybook(book.id, { writing_style: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next)))
                      }
                    >
                      <option value="essay">Elegant Photo Essay</option>
                      <option value="travel">Travel Magazine</option>
                      <option value="cinematic">Cinematic Narrative</option>
                      <option value="memories">Personal Memories</option>
                      <option value="nature">Nature & Discovery</option>
                      <option value="documentary">Documentary</option>
                    </select>
                  </label>
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Length
                    <select
                      className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm"
                      value={book.writing_length || "detailed"}
                      onChange={(event) =>
                        void api.updateStorybook(book.id, { writing_length: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next)))
                      }
                    >
                      <option value="concise">Concise</option>
                      <option value="standard">Standard</option>
                      <option value="detailed">Detailed</option>
                    </select>
                  </label>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Page
                    <select
                      className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm"
                      value={book.page_size}
                      onChange={(event) => void api.updateStorybook(book.id, { page_size: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next)))}
                    >
                      <option value="a4-portrait">A4 portrait</option>
                      <option value="a4-landscape">A4 landscape</option>
                    </select>
                  </label>
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Export
                    <select
                      className="h-9 w-full rounded-md border border-border bg-background px-2 text-sm"
                      value={book.quality}
                      onChange={(event) => void api.updateStorybook(book.id, { quality: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next)))}
                    >
                      <option value="print">Print</option>
                      <option value="screen">Screen</option>
                    </select>
                  </label>
                </div>
                <label className="block space-y-1 text-xs text-muted-foreground">
                  Highlight count
                  <Input
                    type="number"
                    min={1}
                    max={40}
                    value={book.highlight_count}
                    onChange={(event) => {
                      const highlight_count = Math.max(1, Math.min(40, Number(event.target.value) || 1))
                      void api
                        .updateStorybook(book.id, { highlight_count })
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }}
                  />
                </label>
                <Button
                  variant="outline"
                  disabled={busy !== "" || job?.status === "running" || selected.length === 0}
                  onClick={() =>
                    void run("narrate", async () => {
                      if (book.details_state === "review") {
                        await api.approveBookDetails(book.id)
                      }
                      setJob(await api.narrateStorybook(book.id))
                    })
                  }
                >
                  {busy === "narrate" ? "Starting…" : "Write the story"}
                </Button>
                <Button
                  variant="outline"
                  disabled={busy !== "" || job?.status === "running" || !book.narrative}
                  onClick={() =>
                    void run("rewrite", async () => {
                      setJob(await api.rewriteStory(book.id, {}))
                    })
                  }
                >
                  Rewrite the writing
                </Button>
                {book.narrative && <p className="text-xs leading-relaxed text-muted-foreground">{book.narrative.note}</p>}
                {book.narrative && <p className="text-sm leading-relaxed">{book.narrative.text}</p>}
                {book.narrative?.chapters.map((chapter, index) => (
                  <div key={`${chapter.title}-${index}`} className="space-y-2 border-t border-border pt-2">
                    <Input
                      className="h-8 text-sm"
                      value={chapter.title}
                      aria-label={`Chapter ${index + 1} title`}
                      onChange={(event) => {
                        const chapters = book.narrative?.chapters.map((item, itemIndex) => (itemIndex === index ? { ...item, title: event.target.value } : item)) ?? []
                        setBook({ ...book, narrative: book.narrative ? { ...book.narrative, chapters } : book.narrative })
                      }}
                      onBlur={(event) =>
                        void api
                          .updateChapter(book.id, index, { title: event.target.value })
                          .then((next) => setBook((current) => adoptCaptions(current, next)))
                          .catch((err: Error) => setError(err.message))
                      }
                    />
                    <Textarea
                      className="min-h-16 text-xs"
                      value={chapter.opening || ""}
                      placeholder="Chapter opening"
                      onChange={(event) => {
                        const chapters = book.narrative?.chapters.map((item, itemIndex) => (itemIndex === index ? { ...item, opening: event.target.value } : item)) ?? []
                        setBook({ ...book, narrative: book.narrative ? { ...book.narrative, chapters } : book.narrative })
                      }}
                      onBlur={(event) =>
                        void api
                          .updateChapter(book.id, index, { opening: event.target.value })
                          .then((next) => setBook((current) => adoptCaptions(current, next)))
                          .catch((err: Error) => setError(err.message))
                      }
                    />
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busy !== "" || chapter.locked}
                      onClick={() =>
                        void run("chapter", async () => {
                          setJob(await api.rewriteStory(book.id, { chapter_index: index }))
                        })
                      }
                    >
                      Rewrite chapter
                    </Button>
                    {chapter.locked && (
                      <Button size="sm" variant="ghost" onClick={() => void api.updateChapter(book.id, index, { locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                        Unlock chapter
                      </Button>
                    )}
                  </div>
                ))}
                <Button
                  variant="outline"
                  disabled={busy !== "" || job?.status === "running" || book.video_missing}
                  onClick={() =>
                    void run("analyze", async () => {
                      setExportFile(null)
                      setJob(await api.analyzeStorybook(book.id))
                    })
                  }
                >
                  Analyze again
                </Button>
                <p className="text-xs text-muted-foreground">
                  {selected.length} selected · {book.duplicates_removed} near-duplicates removed · {video ? formatWhen(video.taken_at) : ""}
                </p>
              </div>
              <div className="grid grid-cols-2 gap-2">
                {TEMPLATES.map((template) => (
                  <button
                    key={template.id}
                    type="button"
                    onClick={() => void api.updateStorybook(book.id, { template: template.id }).then((next) => setBook((current) => adoptCaptions(current, next)))}
                    className={`rounded-lg border p-3 text-left ${book.template === template.id ? "border-primary" : "border-border"}`}
                  >
                    <span className="mb-2 block h-8 rounded" style={{ background: template.paper, boxShadow: "inset 0 0 0 1px rgba(0,0,0,.15)" }} />
                    <span className="block text-sm">{template.name}</span>
                    <span className="mt-1 block text-[11px] text-muted-foreground">{template.blurb}</span>
                  </button>
                ))}
              </div>
              <div className="overflow-hidden rounded-xl border border-border" style={{ background: paper.paper, color: paper.ink }}>
                <div className="space-y-3 p-4">
                  <p className="text-[10px] uppercase tracking-[0.18em] opacity-70">Preview</p>
                  <h2 className="font-serif text-2xl">{book.title}</h2>
                  {book.subtitle && <p className="text-sm opacity-70">{book.subtitle}</p>}
                  <p className="text-sm opacity-80">{book.description || "Representative frames and scene changes from this video."}</p>
                  <div className={book.template === "contact" ? "grid grid-cols-2 gap-2" : "space-y-3"}>
                    {selected.slice(0, book.template === "contact" ? 6 : 3).map((moment) => (
                      <figure key={moment.id}>
                        <img src={mediaUrl(moment.image_url) || ""} alt="" className="w-full rounded-sm object-contain" />
                        <figcaption className="mt-1 text-xs opacity-80">
                          {moment.essay_title || moment.caption || (moment.scene_change ? "Scene change" : "Representative frame")}
                        </figcaption>
                      </figure>
                    ))}
                  </div>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  disabled={busy !== "" || selected.length === 0}
                  onClick={() =>
                    void run("render", async () => {
                      setExportFile(await api.renderStorybook(book.id))
                    })
                  }
                >
                  {busy === "render" ? "Rendering…" : "Render PDF"}
                </Button>
                {exportFile && (
                  <a className="inline-flex h-9 items-center rounded-md border border-border px-3 text-sm" href={`${API_ORIGIN}${exportFile.file_url}?download=true`}>
                    Download · {exportFile.page_count} pages
                  </a>
                )}
                <Button
                  variant="ghost"
                  onClick={() =>
                    void run("delete", async () => {
                      await api.deleteStorybook(book.id)
                      setBook(null)
                      setExportFile(null)
                      await refreshProjects()
                    })
                  }
                >
                  Delete project
                </Button>
              </div>
              {exportFile && (
                <iframe title="PDF preview" className="h-[640px] w-full rounded-xl border border-border bg-white" src={`${API_ORIGIN}${exportFile.file_url}`} />
              )}
            </>
          )}
        </aside>
      </div>
    </main>
  )
}

async function move(
  book: Storybook,
  momentId: number,
  direction: -1 | 1,
  setBook: (book: Storybook) => void,
  setError: (message: string) => void,
) {
  const ordered = [...book.moments].sort((a, b) => a.position - b.position || a.id - b.id)
  const index = ordered.findIndex((moment) => moment.id === momentId)
  const next = index + direction
  if (index < 0 || next < 0 || next >= ordered.length) return
  const swap = ordered[index]
  ordered[index] = ordered[next]
  ordered[next] = swap
  try {
    setBook(await api.reorderMoments(book.id, ordered.map((moment) => moment.id)))
  } catch (err) {
    setError(err instanceof Error ? err.message : "Could not reorder")
  }
}
