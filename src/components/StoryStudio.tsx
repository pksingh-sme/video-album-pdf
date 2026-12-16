import { useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { BookOpen, ChevronDown, ChevronLeft, ChevronRight, ChevronUp, Loader2, Star } from "lucide-react"
import { API_ORIGIN, api, mediaUrl } from "../lib/api"
import { formatDuration, formatWhen } from "../lib/format"
import type { Job, Moment, Storybook, StoryExport, Video } from "../lib/types"
import { Badge } from "./ui/badge"
import { Button } from "./ui/button"
import { Input } from "./ui/input"
import { Textarea } from "./ui/textarea"

const TEMPLATES = [
  { id: "cinematic", name: "Cinematic Story", blurb: "Dark pages and one large photograph.", paper: "#141210", ink: "#f3eadf" },
  { id: "travel", name: "Travel Journal", blurb: "Warm paper with a date line and a caption.", paper: "#f3ecdf", ink: "#2a2118" },
  { id: "minimal", name: "Minimal Photo Book", blurb: "White space and one photograph at a time.", paper: "#ffffff", ink: "#1c1c1c" },
  { id: "contact", name: "Contact Sheet", blurb: "Several frames on a page, with short labels.", paper: "#f7f7f5", ink: "#1c1c1c" },
]

const STAGES = ["Source", "Frames", "Book details", "Preview"]

const REASONS: Record<string, string> = {
  representative: "Representative",
  scene_change: "Scene change",
  clearer_frame: "Clearer frame",
  balanced_exposure: "Usable exposure",
}

const selectClass = "h-9 w-full rounded-md border border-border bg-background px-2 text-sm text-foreground"

function adoptCaptions(current: Storybook | null, next: Storybook): Storybook {
  if (!current || current.id !== next.id) return next
  return {
    ...next,
    moments: next.moments.map((item) => {
      const previous = current.moments.find((moment) => moment.id === item.id)
      if (!previous) return item
      return {
        ...item,
        caption: previous.caption_locked ? previous.caption : item.caption,
        essay_title: previous.title_locked ? previous.essay_title : item.essay_title,
        essay_body: previous.story_locked ? previous.essay_body : item.essay_body,
      }
    }),
  }
}

function frameNote(moment: Moment): string {
  const summary = (moment.reading?.summary || "").replace(/^At\s+\d+:\d+\.\s*/i, "").trim()
  return summary || moment.caption || (moment.scene_change ? "Scene change" : "Representative frame")
}

function stageIndex(book: Storybook | null): number {
  if (!book || book.moments.length === 0) return 0
  if (!book.details_state && !book.narrative) return 1
  if (!book.narrative) return 2
  return 3
}

type PreviewPage = { key: string; kicker: string; title: string; body: string; moments: Moment[] }

function previewPages(book: Storybook, selected: Moment[]): PreviewPage[] {
  const pages: PreviewPage[] = [
    { key: "cover", kicker: "Cover", title: book.title || "Untitled", body: book.subtitle, moments: [] },
    { key: "intro", kicker: "Introduction", title: book.title || "Untitled", body: book.description || "The introduction appears here after the book details are written.", moments: [] },
  ]
  if (book.template === "contact") {
    for (let index = 0; index < Math.max(selected.length, 1); index += 6) {
      pages.push({ key: `sheet-${index}`, kicker: "Photographs", title: "Contact sheet", body: "", moments: selected.slice(index, index + 6) })
    }
  } else if (selected.length === 0) {
    pages.push({ key: "empty", kicker: "Photograph", title: "No frames selected", body: "Include a frame to see it on a page.", moments: [] })
  } else {
    selected.forEach((moment) => {
      pages.push({
        key: `photo-${moment.id}`,
        kicker: `Scene ${moment.scene_index + 1} · ${formatDuration(moment.timestamp)}`,
        title: moment.essay_title || moment.caption || "Photograph",
        body: moment.essay_body || moment.caption,
        moments: [moment],
      })
    })
  }
  pages.push({ key: "close", kicker: "Closing", title: "Closing", body: book.closing || "The closing appears here.", moments: [] })
  return pages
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
  const [openFrame, setOpenFrame] = useState<number | null>(null)
  const [pageIndex, setPageIndex] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [previewOpen, setPreviewOpen] = useState(true)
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
  const pages = useMemo(() => (book ? previewPages(book, selected) : []), [book, selected])
  const paper = TEMPLATES.find((item) => item.id === book?.template) ?? TEMPLATES[0]
  const video = videos.find((item) => item.id === book?.video_id)
  const activeStage = stageIndex(book)
  const page = pages[Math.min(pageIndex, Math.max(pages.length - 1, 0))]

  useEffect(() => {
    setPageIndex(0)
    setOpenFrame(null)
  }, [book?.id, book?.template])

  useEffect(() => {
    setPageIndex((current) => Math.min(current, Math.max(pages.length - 1, 0)))
  }, [pages.length])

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

  function goTo(id: string) {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" })
  }

  function saveBook(patch: Parameters<typeof api.updateStorybook>[1]) {
    if (!book) return
    void api
      .updateStorybook(book.id, patch)
      .then((next) => setBook((current) => adoptCaptions(current, next)))
      .catch((err: Error) => setError(err.message))
  }

  function suggest(fields?: string[]) {
    if (!book) return
    void run("details", async () => {
      const needsRead = !fields && !book.details_state && selected.some((moment) => !moment.reading)
      setJob(await api.suggestBookDetails(book.id, needsRead, fields))
    })
  }

  return (
    <main className="min-w-0 flex-1">
      <header className="border-b border-border px-6 py-5">
        <div className="flex items-center gap-2 text-primary">
          <BookOpen className="h-4 w-4" />
          <span className="text-xs uppercase tracking-[0.18em]">Storybook studio</span>
        </div>
        <h1 className="mt-1 font-serif text-3xl">Make a photo story from a video</h1>
        <nav className="mt-4 flex flex-wrap gap-2" aria-label="Studio stages">
          {STAGES.map((label, index) => (
            <button
              key={label}
              type="button"
              aria-current={index === activeStage ? "step" : undefined}
              onClick={() => goTo(["stage-source", "stage-frames", "stage-details", "stage-preview"][index])}
              className={`rounded-full px-3 py-1 text-sm ${index === activeStage ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground"}`}
            >
              {index + 1}. {label}
            </button>
          ))}
        </nav>
      </header>

      <div className="space-y-8 px-6 py-6">
        {job && (
          <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
            <span className="flex items-center gap-2">
              {job.status === "running" && <Loader2 className="h-4 w-4 animate-spin" />}
              {job.message || job.status}
            </span>
            {job.status === "running" && (
              <Button size="sm" variant="ghost" onClick={() => void api.cancelJob(job.id).then(setJob).catch((err: Error) => setError(err.message))}>
                Cancel
              </Button>
            )}
          </div>
        )}
        {error && <p className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}

        <section id="stage-source" className="scroll-mt-4 space-y-4">
          <SectionHeading step="1" title="Choose a video" />
          <form
            className="grid gap-3 rounded-xl border border-border bg-card p-4 md:grid-cols-2 xl:grid-cols-3"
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
              <select className={selectClass} value={videoId} onChange={(event) => setVideoId(event.target.value ? Number(event.target.value) : "")}>
                <option value="">Choose from the matches</option>
                {videos.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.title}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Working title
              <Input value={title} placeholder="Optional, the writer can replace it" onChange={(event) => setTitle(event.target.value)} />
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Analysis
              <select className={selectClass} value={profile} onChange={(event) => setProfile(event.target.value)}>
                <option value="quick">Quick — fewer scene marks</option>
                <option value="balanced">Balanced</option>
                <option value="detailed">Detailed — more scene marks</option>
              </select>
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Highlights
              <Input type="number" min={1} max={40} value={count} onChange={(event) => setCount(Math.max(1, Math.min(40, Number(event.target.value) || 1)))} />
            </label>
            <div className="flex items-end">
              <Button type="submit" disabled={videoId === "" || busy !== "" || job?.status === "running"}>
                {busy === "create" ? "Starting…" : "Analyze and open"}
              </Button>
            </div>
            <div className="flex flex-wrap gap-1 md:col-span-2 xl:col-span-3">
              {[6, 10, 15, 20].map((value) => (
                <button key={value} type="button" className={`rounded-md border px-2 py-0.5 text-xs ${count === value ? "border-primary text-primary" : "border-border text-muted-foreground"}`} onClick={() => setCount(value)}>
                  {value}
                </button>
              ))}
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
        </section>

        {book && (
          <>
          <div className="grid items-start gap-8 xl:grid-cols-[minmax(0,1.2fr)_minmax(420px,0.8fr)]">
            <section id="stage-frames" className="scroll-mt-4 space-y-4">
              <SectionHeading step="2" title="Review the frames" note={`${selected.length} included · ${book.duplicates_removed} near-duplicates removed${video ? ` · ${formatWhen(video.taken_at)}` : ""}`} />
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
                    aria-label={`Seek to ${formatDuration(moment.timestamp)}`}
                    onClick={() => seek(moment)}
                    className={`absolute top-1.5 h-3 w-3 -translate-x-1/2 rounded-full border ${moment.selected ? "border-primary bg-primary" : "border-muted-foreground bg-background"}`}
                    style={{ left: `${book.duration > 0 ? (moment.timestamp / book.duration) * 100 : 0}%` }}
                  />
                ))}
              </div>
              {book.analysis_note && <p className="text-sm leading-relaxed text-muted-foreground">{book.analysis_note}</p>}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {book.moments.map((moment) => (
                  <FrameCard
                    key={moment.id}
                    moment={moment}
                    open={openFrame === moment.id}
                    busy={busy !== ""}
                    onSeek={() => seek(moment)}
                    onToggle={() => setOpenFrame((current) => (current === moment.id ? null : moment.id))}
                    onPatch={(patch) => void run("moment", async () => setBook(await api.updateMoment(moment.id, patch)))}
                    onCaption={(caption) => {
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
                    onEssay={(patch) => setBook({ ...book, moments: book.moments.map((item) => (item.id === moment.id ? { ...item, ...patch } : item)) })}
                    onEssayBlur={(patch) =>
                      void api
                        .updateMoment(moment.id, patch)
                        .then((next) => setBook((current) => adoptCaptions(current, next)))
                        .catch((err: Error) => setError(err.message))
                    }
                    onReread={() => void run("reread", async () => setBook(await api.rereadMoment(moment.id)))}
                    onRewrite={() => void run("rewrite", async () => setJob(await api.rewriteStory(book.id, { moment_id: moment.id })))}
                    onMove={(direction) => void move(book, moment.id, direction, setBook, setError)}
                  />
                ))}
              </div>
              {book.moments.length === 0 && book.status !== "analyzing" && job?.status !== "running" && (
                <p className="text-sm text-muted-foreground">This story has no frames yet. Analyze it to build the sequence.</p>
              )}
              <div className="flex flex-wrap items-end gap-3">
                <label className="w-28 space-y-1 text-xs text-muted-foreground">
                  Highlight count
                  <Input
                    type="number"
                    min={1}
                    max={40}
                    value={book.highlight_count}
                    onChange={(event) => {
                      const highlight_count = Math.max(1, Math.min(40, Number(event.target.value) || 1))
                      saveBook({ highlight_count })
                    }}
                  />
                </label>
                <Button variant="outline" disabled={busy !== "" || job?.status === "running" || book.video_missing} onClick={() => void run("analyze", async () => { setExportFile(null); setJob(await api.analyzeStorybook(book.id)) })}>
                  Analyze again
                </Button>
              </div>
            </section>

            <section id="stage-details" className={`scroll-mt-4 space-y-4 rounded-xl border bg-card p-5 ${book.details_state === "review" ? "border-primary" : "border-border"}`}>
                <SectionHeading step="3" title="Book details" note="Four fields, written from the saved vision notes. Regenerating does not look at the pictures again." />
                {book.details_note && <p className="text-sm leading-relaxed text-muted-foreground">{book.details_note}</p>}
                {book.details_state === "approved" && <p className="text-sm text-muted-foreground">These details are locked, so the story keeps them.</p>}
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" disabled={busy !== "" || job?.status === "running" || selected.length === 0} onClick={() => suggest()}>
                    {book.details_state ? "Regenerate all" : "Suggest book details"}
                  </Button>
                  <Button size="sm" disabled={busy !== "" || job?.status === "running" || !book.title.trim()} onClick={() => void run("approve", async () => { const next = await api.approveBookDetails(book.id); setBook((current) => adoptCaptions(current, next)) })}>
                    Use these details
                  </Button>
                </div>
                <DetailField
                  label="Title"
                  locked={book.title_locked}
                  onRegenerate={() => suggest(["title"])}
                  onUnlock={() => saveBook({ title_locked: false })}
                  disabled={busy !== "" || job?.status === "running" || selected.length === 0}
                >
                  <Input value={book.title} onChange={(event) => setBook({ ...book, title: event.target.value })} onBlur={(event) => saveBook({ title: event.target.value })} />
                </DetailField>
                <DetailField label="Subtitle" locked={book.subtitle_locked} onRegenerate={() => suggest(["subtitle"])} onUnlock={() => saveBook({ subtitle_locked: false })} disabled={busy !== "" || job?.status === "running" || selected.length === 0}>
                  <Input value={book.subtitle} onChange={(event) => setBook({ ...book, subtitle: event.target.value })} onBlur={(event) => saveBook({ subtitle: event.target.value })} />
                </DetailField>
                <DetailField label="Introduction" locked={book.intro_locked} onRegenerate={() => suggest(["introduction"])} onUnlock={() => saveBook({ intro_locked: false })} disabled={busy !== "" || job?.status === "running" || selected.length === 0}>
                  <Textarea className="min-h-28 text-sm leading-relaxed" value={book.description} onChange={(event) => setBook({ ...book, description: event.target.value })} onBlur={(event) => saveBook({ description: event.target.value })} />
                </DetailField>
                <DetailField label="Closing" locked={book.closing_locked} onRegenerate={() => suggest(["closing"])} onUnlock={() => saveBook({ closing_locked: false })} disabled={busy !== "" || job?.status === "running" || selected.length === 0}>
                  <Textarea className="min-h-24 text-sm leading-relaxed" value={book.closing} onChange={(event) => setBook({ ...book, closing: event.target.value })} onBlur={(event) => saveBook({ closing: event.target.value })} />
                </DetailField>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Writing style
                    <select className={selectClass} value={book.writing_style || "essay"} onChange={(event) => saveBook({ writing_style: event.target.value })}>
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
                    <select className={selectClass} value={book.writing_length || "detailed"} onChange={(event) => saveBook({ writing_length: event.target.value })}>
                      <option value="concise">Concise</option>
                      <option value="standard">Standard</option>
                      <option value="detailed">Detailed</option>
                    </select>
                  </label>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button variant="outline" disabled={busy !== "" || job?.status === "running" || selected.length === 0} onClick={() => void run("narrate", async () => { if (book.details_state === "review") await api.approveBookDetails(book.id); setJob(await api.narrateStorybook(book.id)) })}>
                    {busy === "narrate" ? "Starting…" : "Write the story"}
                  </Button>
                  <Button variant="outline" disabled={busy !== "" || job?.status === "running" || !book.narrative} onClick={() => void run("rewrite", async () => setJob(await api.rewriteStory(book.id, {})))}>
                    Rewrite the writing
                  </Button>
                </div>
                {book.narrative && <p className="text-sm leading-relaxed text-muted-foreground">{book.narrative.note}</p>}
                {book.narrative?.chapters.map((chapter, index) => (
                  <div key={`${chapter.title}-${index}`} className="space-y-2 border-t border-border pt-3">
                    <Input
                      className="h-9 text-sm"
                      value={chapter.title}
                      aria-label={`Chapter ${index + 1} title`}
                      onChange={(event) => {
                        const chapters = book.narrative?.chapters.map((item, itemIndex) => (itemIndex === index ? { ...item, title: event.target.value } : item)) ?? []
                        setBook({ ...book, narrative: book.narrative ? { ...book.narrative, chapters } : book.narrative })
                      }}
                      onBlur={(event) => void api.updateChapter(book.id, index, { title: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next))).catch((err: Error) => setError(err.message))}
                    />
                    <Textarea
                      className="min-h-16 text-sm"
                      value={chapter.opening || ""}
                      placeholder="Chapter opening"
                      onChange={(event) => {
                        const chapters = book.narrative?.chapters.map((item, itemIndex) => (itemIndex === index ? { ...item, opening: event.target.value } : item)) ?? []
                        setBook({ ...book, narrative: book.narrative ? { ...book.narrative, chapters } : book.narrative })
                      }}
                      onBlur={(event) => void api.updateChapter(book.id, index, { opening: event.target.value }).then((next) => setBook((current) => adoptCaptions(current, next))).catch((err: Error) => setError(err.message))}
                    />
                    <div className="flex gap-2">
                      <Button size="sm" variant="ghost" disabled={busy !== "" || chapter.locked} onClick={() => void run("chapter", async () => setJob(await api.rewriteStory(book.id, { chapter_index: index })))}>
                        Rewrite chapter
                      </Button>
                      {chapter.locked && (
                        <Button size="sm" variant="ghost" onClick={() => void api.updateChapter(book.id, index, { locked: false }).then((next) => setBook((current) => adoptCaptions(current, next)))}>
                          Unlock chapter
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
            </section>
          </div>

              <section id="stage-preview" className="scroll-mt-4 space-y-5">
                <SectionHeading step="4" title="Preview and export" note="The paper below is a reading preview. The PDF is created only when you render it." />
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  {TEMPLATES.map((template) => {
                    const chosen = book.template === template.id
                    return (
                      <button
                        key={template.id}
                        type="button"
                        aria-pressed={chosen}
                        onClick={() => saveBook({ template: template.id })}
                        className={`rounded-xl border p-3 text-left ${chosen ? "border-primary" : "border-border"}`}
                      >
                        <TemplateSketch id={template.id} paper={template.paper} ink={template.ink} />
                        <span className="block text-sm">{template.name}</span>
                        <span className="mt-1 block text-xs leading-relaxed text-muted-foreground">{template.blurb}</span>
                        {chosen && <span className="mt-2 block text-xs text-primary">Selected</span>}
                      </button>
                    )
                  })}
                </div>
                <div className="grid max-w-xl gap-3 sm:grid-cols-2">
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Page
                    <select className={selectClass} value={book.page_size} onChange={(event) => saveBook({ page_size: event.target.value })}>
                      <option value="a4-portrait">A4 portrait</option>
                      <option value="a4-landscape">A4 landscape</option>
                    </select>
                  </label>
                  <label className="space-y-1 text-xs text-muted-foreground">
                    Export quality
                    <select className={selectClass} value={book.quality} onChange={(event) => saveBook({ quality: event.target.value })}>
                      <option value="print">Print</option>
                      <option value="screen">Screen</option>
                    </select>
                  </label>
                </div>
                <div className="overflow-hidden rounded-xl border border-border">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-card px-3 py-2">
                    <p className="text-sm">Book preview</p>
                    <div className="flex items-center gap-1">
                      <Button size="sm" variant="ghost" aria-label="Previous page" disabled={!previewOpen || pageIndex <= 0} onClick={() => setPageIndex((current) => Math.max(0, current - 1))}>
                        <ChevronLeft className="h-4 w-4" />
                      </Button>
                      <span className="min-w-16 text-center text-xs text-muted-foreground">
                        {pages.length ? Math.min(pageIndex + 1, pages.length) : 0} / {pages.length}
                      </span>
                      <Button size="sm" variant="ghost" aria-label="Next page" disabled={!previewOpen || pageIndex >= pages.length - 1} onClick={() => setPageIndex((current) => Math.min(pages.length - 1, current + 1))}>
                        <ChevronRight className="h-4 w-4" />
                      </Button>
                      <Button size="sm" variant="ghost" aria-label="Zoom out" onClick={() => setZoom((current) => Math.max(0.85, Number((current - 0.1).toFixed(2))))}>
                        −
                      </Button>
                      <span className="w-10 text-center text-xs text-muted-foreground">{Math.round(zoom * 100)}%</span>
                      <Button size="sm" variant="ghost" aria-label="Zoom in" onClick={() => setZoom((current) => Math.min(1.4, Number((current + 0.1).toFixed(2))))}>
                        +
                      </Button>
                      <Button size="sm" variant="ghost" aria-expanded={previewOpen} onClick={() => setPreviewOpen((current) => !current)}>
                        {previewOpen ? "Collapse" : "Expand"}
                      </Button>
                    </div>
                  </div>
                  {previewOpen && page && (
                    <div className="overflow-auto bg-[#2a241e] p-6" style={{ maxHeight: zoom > 1.05 ? 820 : 640 }}>
                      <article className="mx-auto min-h-[520px] rounded-sm px-10 py-10 shadow-lg" style={{ background: paper.paper, color: paper.ink, width: `${Math.round(680 * zoom)}px` }}>
                        <p className="text-[11px] uppercase tracking-[0.18em] opacity-60">{page.kicker}</p>
                        <h2 className="mt-3 font-serif text-3xl leading-tight">{page.title}</h2>
                        {page.body && <p className="mt-4 text-base leading-relaxed opacity-80">{page.body}</p>}
                        {page.moments.length > 0 && (
                          <div className={page.moments.length > 1 ? "mt-4 grid grid-cols-2 gap-2" : "mt-4"}>
                            {page.moments.map((moment) => (
                              <figure key={moment.id}>
                                <img src={mediaUrl(moment.image_url) || ""} alt="" className="w-full rounded-sm object-contain" />
                                <figcaption className="mt-1 text-xs opacity-75">{moment.essay_title || moment.caption || formatDuration(moment.timestamp)}</figcaption>
                              </figure>
                            ))}
                          </div>
                        )}
                      </article>
                    </div>
                  )}
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button disabled={busy !== "" || selected.length === 0} onClick={() => void run("render", async () => setExportFile(await api.renderStorybook(book.id)))}>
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
                  <div className="space-y-2">
                    <p className="text-sm text-muted-foreground">Exported PDF · {exportFile.page_count} pages</p>
                    <iframe title="Exported PDF" className="h-[640px] w-full rounded-xl border border-border bg-white" src={`${API_ORIGIN}${exportFile.file_url}`} />
                  </div>
                )}
              </section>
          </>
        )}
      </div>
    </main>
  )
}

function SectionHeading({ step, title, note }: { step: string; title: string; note?: string }) {
  return (
    <div>
      <p className="text-xs uppercase tracking-[0.16em] text-primary">Stage {step}</p>
      <h2 className="font-serif text-2xl">{title}</h2>
      {note && <p className="mt-1 max-w-2xl text-sm leading-relaxed text-muted-foreground">{note}</p>}
    </div>
  )
}

function DetailField({
  label,
  locked,
  disabled,
  onRegenerate,
  onUnlock,
  children,
}: {
  label: string
  locked: boolean
  disabled: boolean
  onRegenerate: () => void
  onUnlock: () => void
  children: ReactNode
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">{label}{locked ? " · edited" : ""}</span>
        <span className="flex gap-1">
          <Button size="sm" variant="ghost" disabled={disabled || locked} onClick={onRegenerate}>
            Regenerate
          </Button>
          {locked && (
            <Button size="sm" variant="ghost" onClick={onUnlock}>
              Unlock
            </Button>
          )}
        </span>
      </div>
      {children}
    </div>
  )
}

function TemplateSketch({ id, paper, ink }: { id: string; paper: string; ink: string }) {
  return (
    <span className="mb-3 flex h-16 rounded-md p-1.5" style={{ background: paper, boxShadow: "inset 0 0 0 1px rgba(0,0,0,.12)" }}>
      {id === "contact" ? (
        <span className="grid flex-1 grid-cols-2 gap-1">
          {[0, 1, 2, 3].map((item) => (
            <span key={item} className="rounded-[2px]" style={{ background: ink, opacity: 0.35 }} />
          ))}
        </span>
      ) : id === "minimal" ? (
        <span className="m-auto block h-8 w-12 rounded-[2px]" style={{ background: ink, opacity: 0.28 }} />
      ) : (
        <span className="flex flex-1 gap-1">
          <span className="w-1/2 rounded-[2px]" style={{ background: ink, opacity: id === "cinematic" ? 0.55 : 0.22 }} />
          <span className="flex flex-1 flex-col justify-end gap-1">
            <span className="h-1 rounded" style={{ background: ink, opacity: 0.5 }} />
            <span className="h-1 w-2/3 rounded" style={{ background: ink, opacity: 0.3 }} />
          </span>
        </span>
      )}
    </span>
  )
}

function FrameCard({
  moment,
  open,
  busy,
  onSeek,
  onToggle,
  onPatch,
  onCaption,
  onEssay,
  onEssayBlur,
  onReread,
  onRewrite,
  onMove,
}: {
  moment: Moment
  open: boolean
  busy: boolean
  onSeek: () => void
  onToggle: () => void
  onPatch: (patch: { selected?: boolean; is_cover?: boolean; story_locked?: boolean; title_locked?: boolean; caption_locked?: boolean }) => void
  onCaption: (caption: string) => void
  onEssay: (patch: Partial<Moment>) => void
  onEssayBlur: (patch: { essay_title?: string; essay_body?: string }) => void
  onReread: () => void
  onRewrite: () => void
  onMove: (direction: -1 | 1) => void
}) {
  return (
    <article className={`flex h-full flex-col overflow-hidden rounded-xl border bg-card ${moment.selected ? "border-border" : "border-border opacity-60"}`}>
      <button type="button" className="block w-full" onClick={onSeek}>
        <img src={mediaUrl(moment.image_url) || ""} alt="" className="aspect-video w-full bg-black object-contain" />
      </button>
      <div className="flex flex-1 flex-col gap-2 p-3">
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>{formatDuration(moment.timestamp)}</span>
          <span>Scene {moment.scene_index + 1}</span>
        </div>
        <p className="line-clamp-2 min-h-10 text-sm leading-snug">{frameNote(moment)}</p>
        {moment.comparison_note && <p className="text-xs leading-snug text-muted-foreground">{moment.comparison_note}</p>}
        <div className="mt-auto flex items-center justify-between gap-2">
          <button type="button" className={`rounded-full px-2.5 py-1 text-xs ${moment.selected ? "bg-primary text-primary-foreground" : "bg-secondary text-muted-foreground"}`} onClick={() => onPatch({ selected: !moment.selected })}>
            {moment.selected ? "Included" : "Excluded"}
          </button>
          <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground" aria-expanded={open} onClick={onToggle}>
            Details
            <ChevronDown className={`h-3.5 w-3.5 ${open ? "rotate-180" : ""}`} />
          </button>
        </div>
        {open && (
          <div className="space-y-2 border-t border-border pt-2">
            <div className="flex flex-wrap gap-1">
              {moment.reasons.map((reason) => (
                <Badge key={reason}>{REASONS[reason] || reason}</Badge>
              ))}
              {moment.group_size > 1 && <Badge>{moment.group_size} similar, 1 kept</Badge>}
              {moment.is_cover && <Badge>Cover</Badge>}
            </div>
            {moment.selected && (
              <>
                <Input className="h-8 text-sm" value={moment.essay_title} placeholder="Photograph title" aria-label="Photograph title" onChange={(event) => onEssay({ essay_title: event.target.value })} onBlur={(event) => onEssayBlur({ essay_title: event.target.value })} />
                <Textarea className="min-h-24 text-sm" value={moment.essay_body} placeholder="The story of this photograph" aria-label="Photograph story" onChange={(event) => onEssay({ essay_body: event.target.value })} onBlur={(event) => onEssayBlur({ essay_body: event.target.value })} />
              </>
            )}
            <Textarea className="min-h-16 text-sm" value={moment.caption} aria-label="Caption" placeholder={moment.scene_change ? "Scene change" : "Representative frame"} onChange={(event) => onCaption(event.target.value)} />
            <div className="flex flex-wrap gap-1">
              <Button size="sm" variant="ghost" disabled={busy} onClick={onReread}>Retry vision</Button>
              <Button size="sm" variant="ghost" disabled={busy || (moment.story_locked && moment.title_locked)} onClick={onRewrite}>Rewrite</Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => onPatch({ caption_locked: !moment.caption_locked })}>
                {moment.caption_locked ? "Unlock caption" : "Lock caption"}
              </Button>
              {moment.selected && (
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => onPatch({ title_locked: !moment.title_locked })}>
                  {moment.title_locked ? "Unlock title" : "Lock title"}
                </Button>
              )}
              {moment.selected && (
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => onPatch({ story_locked: !moment.story_locked })}>
                  {moment.story_locked ? "Unlock story" : "Lock story"}
                </Button>
              )}
              <Button size="sm" variant="outline" disabled={busy} onClick={() => onPatch({ selected: !moment.selected })}>{moment.selected ? "Remove" : "Add"}</Button>
              <Button size="sm" variant="ghost" disabled={busy} aria-label="Use as cover" onClick={() => onPatch({ is_cover: true })}>
                <Star className={moment.is_cover ? "h-3.5 w-3.5 fill-primary text-primary" : "h-3.5 w-3.5"} />
              </Button>
              <Button size="sm" variant="ghost" aria-label="Move earlier" onClick={() => onMove(-1)}>
                <ChevronUp className="h-3.5 w-3.5" />
              </Button>
              <Button size="sm" variant="ghost" aria-label="Move later" onClick={() => onMove(1)}>
                <ChevronDown className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        )}
      </div>
    </article>
  )
}

async function move(book: Storybook, momentId: number, direction: -1 | 1, setBook: (book: Storybook) => void, setError: (message: string) => void) {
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
