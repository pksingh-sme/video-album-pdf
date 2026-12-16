import { useEffect, useMemo, useState, type ReactNode } from "react"
import { BookOpen, Clapperboard, FolderOpen, Loader2, Moon, Search, Star, Sun } from "lucide-react"
import { PlayerDialog } from "./components/PlayerDialog"
import { StoryStudio } from "./components/StoryStudio"
import { Badge } from "./components/ui/badge"
import { Button } from "./components/ui/button"
import { Input } from "./components/ui/input"
import { VideoCard } from "./components/VideoCard"
import { api, pickFolder } from "./lib/api"
import { formatBytes } from "./lib/format"
import type { Album, Job, SystemInfo, Tag, Video } from "./lib/types"

type Filter = { albumId?: number; tagId?: number; favorite: boolean }

export default function App() {
  const [videos, setVideos] = useState<Video[]>([])
  const [total, setTotal] = useState(0)
  const [albums, setAlbums] = useState<Album[]>([])
  const [tags, setTags] = useState<Tag[]>([])
  const [system, setSystem] = useState<SystemInfo | null>(null)
  const [query, setQuery] = useState("")
  const [debouncedQuery, setDebouncedQuery] = useState("")
  const [sort, setSort] = useState("imported")
  const [filter, setFilter] = useState<Filter>({ favorite: false })
  const [folder, setFolder] = useState("")
  const [job, setJob] = useState<Job | null>(null)
  const [selected, setSelected] = useState<Video | null>(null)
  const [albumName, setAlbumName] = useState("")
  const [model, setModel] = useState("gemma3:270m")
  const [visionModel, setVisionModel] = useState("")
  const [writerModel, setWriterModel] = useState("")
  const [visionNote, setVisionNote] = useState("")
  const [error, setError] = useState("")
  const [engine, setEngine] = useState<"starting" | "ready" | "down">("starting")
  const [loading, setLoading] = useState(true)
  const [view, setView] = useState<"library" | "story">("library")
  const [theme, setTheme] = useState<"dark" | "light">(() => (window.localStorage.getItem("videoalbum-theme") === "light" ? "light" : "dark"))

  useEffect(() => {
    document.documentElement.classList.toggle("light", theme === "light")
    window.localStorage.setItem("videoalbum-theme", theme)
  }, [theme])

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(query), 250)
    return () => window.clearTimeout(timer)
  }, [query])

  useEffect(() => {
    let stopped = false
    async function ping() {
      try {
        await api.health()
        if (!stopped) setEngine("ready")
      } catch {
        if (!stopped) setEngine("down")
      }
    }
    void ping()
    const timer = window.setInterval(ping, 3000)
    return () => {
      stopped = true
      window.clearInterval(timer)
    }
  }, [])

  useEffect(() => {
    if (engine !== "ready") return
    void api.system().then(setSystem).catch(() => setSystem(null))
    void api.settings().then((settings) => {
      setModel(settings.ollama_model)
      setVisionModel(settings.vision_model || "")
      setWriterModel(settings.writer_model || "")
    }).catch(() => undefined)
  }, [engine])

  async function refreshLists() {
    const [nextAlbums, nextTags] = await Promise.all([api.albums(), api.tags()])
    setAlbums(nextAlbums)
    setTags(nextTags)
  }

  useEffect(() => {
    if (engine !== "ready") return
    let cancel = false
    setLoading(true)
    setError("")
    api
      .videos({
        q: debouncedQuery,
        sort,
        album_id: filter.albumId,
        tag_id: filter.tagId,
        favorite: filter.favorite || undefined,
      })
      .then((page) => {
        if (cancel) return
        setVideos(page.items)
        setTotal(page.total)
      })
      .catch((err: Error) => {
        if (!cancel) setError(err.message)
      })
      .finally(() => {
        if (!cancel) setLoading(false)
      })
    void refreshLists().catch(() => undefined)
    return () => {
      cancel = true
    }
  }, [engine, debouncedQuery, sort, filter])

  useEffect(() => {
    if (!job || job.status === "done" || job.status === "error") return
    const timer = window.setInterval(() => {
      void api
        .job(job.id)
        .then((next) => {
          setJob(next)
          if (next.status === "done" || next.status === "error") {
            setFilter((current) => ({ ...current }))
          }
        })
        .catch((err: Error) => setError(err.message))
    }, 400)
    return () => window.clearInterval(timer)
  }, [job?.id, job?.status])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null
      if (event.key === "/" && target && !["INPUT", "TEXTAREA"].includes(target.tagName)) {
        event.preventDefault()
        document.getElementById("library-search")?.focus()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  const heading = useMemo(() => {
    if (filter.favorite) return "Favorites"
    if (filter.albumId) return albums.find((album) => album.id === filter.albumId)?.name ?? "Album"
    if (filter.tagId) return tags.find((tag) => tag.id === filter.tagId)?.name ?? "Tag"
    return "Library"
  }, [filter, albums, tags])

  async function importFolder() {
    setError("")
    try {
      const started = await api.importFolder(folder.trim())
      setJob(started)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed")
    }
  }

  const processed = job ? job.done + job.skipped + job.failed : 0
  const progress = job && job.total > 0 ? Math.round((processed / job.total) * 100) : job?.status === "running" ? 8 : 0

  return (
    <div className="flex min-h-screen">
      <aside className="flex w-64 shrink-0 flex-col border-r border-border bg-card/70">
        <div className="flex items-center gap-2 px-4 py-5">
          <Clapperboard className="h-5 w-5 text-primary" />
          <div>
            <div className="font-serif text-xl leading-none">Video Album</div>
            <div className="mt-1 text-[11px] text-muted-foreground">On this computer</div>
          </div>
        </div>
        <nav className="space-y-1 px-3">
          <FilterButton active={view === "story"} onClick={() => setView("story")}>
            <BookOpen className="h-3.5 w-3.5" /> Storybook
          </FilterButton>
          <FilterButton active={view === "library" && !filter.albumId && !filter.tagId && !filter.favorite} onClick={() => { setView("library"); setFilter({ favorite: false }) }}>
            All videos
          </FilterButton>
          <FilterButton active={view === "library" && filter.favorite} onClick={() => { setView("library"); setFilter({ favorite: true }) }}>
            <Star className="h-3.5 w-3.5" /> Favorites
          </FilterButton>
        </nav>
        <div className="mt-5 px-4 text-[11px] uppercase tracking-wider text-muted-foreground">Albums</div>
        <div className="mt-2 space-y-1 px-3">
          {albums.map((album) => (
            <FilterButton key={album.id} active={view === "library" && filter.albumId === album.id} onClick={() => { setView("library"); setFilter({ favorite: false, albumId: album.id }) }}>
              <span className="truncate">{album.name}</span>
              <span className="ml-auto text-[11px] text-muted-foreground">{album.video_count}</span>
            </FilterButton>
          ))}
          {filter.albumId && (
            <button
              type="button"
              className="px-2.5 text-left text-xs text-muted-foreground hover:text-destructive"
              onClick={() => {
                const album = albums.find((item) => item.id === filter.albumId)
                if (!album) return
                void api
                  .deleteAlbum(album.id)
                  .then(() => {
                    setFilter({ favorite: false })
                    return refreshLists()
                  })
                  .catch((err: Error) => setError(err.message))
              }}
            >
              Delete this album
            </button>
          )}
          <form
            className="flex gap-1 pt-1"
            onSubmit={(event) => {
              event.preventDefault()
              if (!albumName.trim()) return
              void api
                .createAlbum(albumName.trim())
                .then(() => {
                  setAlbumName("")
                  return refreshLists()
                })
                .catch((err: Error) => setError(err.message))
            }}
          >
            <Input value={albumName} placeholder="New album" onChange={(event) => setAlbumName(event.target.value)} />
            <Button type="submit" size="sm" variant="outline">
              Add
            </Button>
          </form>
        </div>
        <div className="mt-5 px-4 text-[11px] uppercase tracking-wider text-muted-foreground">Tags</div>
        <div className="mt-2 flex flex-wrap gap-1.5 px-4">
          {tags.map((tag) => (
            <button key={tag.id} type="button" onClick={() => { setView("library"); setFilter({ favorite: false, tagId: tag.id }) }}>
              <Badge className={filter.tagId === tag.id ? "border-primary text-primary" : ""}>
                {tag.name} {tag.count}
              </Badge>
            </button>
          ))}
          {tags.length === 0 && <span className="text-xs text-muted-foreground">Tags appear when you add them.</span>}
        </div>
        <div className="mt-auto space-y-2 border-t border-border p-4 text-[11px] leading-relaxed text-muted-foreground">
          <button
            type="button"
            className="flex items-center gap-1 text-left hover:text-foreground"
            onClick={() => setTheme((current) => (current === "dark" ? "light" : "dark"))}
          >
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
            {theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <div>Engine {engine === "ready" ? "ready" : engine === "starting" ? "starting" : "not reachable"}</div>
          {system && (
            <>
              <div>Quick Sync {system.qsv.available ? "available" : "off"}</div>
              <div>Ollama {system.ollama.reachable ? system.ollama.configured_model : "offline"}</div>
              <div>
                Vision {system.ollama.active_vision_model || "not in use"}
                {system.ollama.vision_models?.length ? ` · installed ${system.ollama.vision_models.join(", ")}` : " · no vision model installed"}
              </div>
              <form
                className="flex gap-1"
                onSubmit={(event) => {
                  event.preventDefault()
                  void api
                    .saveSettings({ ollama_model: model })
                    .then(() => api.system())
                    .then(setSystem)
                    .catch((err: Error) => setError(err.message))
                }}
              >
                <Input className="h-7 text-[11px]" value={model} onChange={(event) => setModel(event.target.value)} aria-label="Text model" placeholder="Text model" />
                <Button type="submit" size="sm" variant="ghost">
                  Save
                </Button>
              </form>
              <form
                className="flex gap-1"
                onSubmit={(event) => {
                  event.preventDefault()
                  void api
                    .saveSettings({ writer_model: writerModel })
                    .then(() => api.system())
                    .then(setSystem)
                    .catch((err: Error) => setError(err.message))
                }}
              >
                <Input className="h-7 text-[11px]" value={writerModel} placeholder="Story writer, blank prefers qwen2.5:3b" onChange={(event) => setWriterModel(event.target.value)} aria-label="Story writer" />
                <Button type="submit" size="sm" variant="ghost">
                  Save
                </Button>
              </form>
              <form
                className="flex gap-1"
                onSubmit={(event) => {
                  event.preventDefault()
                  void api
                    .saveSettings({ vision_model: visionModel })
                    .then(() => api.system())
                    .then(setSystem)
                    .catch((err: Error) => setError(err.message))
                }}
              >
                <Input className="h-7 text-[11px]" value={visionModel} placeholder="Vision model, blank uses moondream if installed" onChange={(event) => setVisionModel(event.target.value)} aria-label="Vision model" />
                <Button type="submit" size="sm" variant="ghost">
                  Save
                </Button>
              </form>
              <button
                type="button"
                className="text-left hover:text-foreground"
                onClick={() => {
                  setVisionNote("Testing the vision model…")
                  void api
                    .testVision()
                    .then((result) => setVisionNote(result.ok ? `${result.model}: ${result.observation}` : result.detail))
                    .catch((err: Error) => setVisionNote(err.message))
                }}
              >
                Test vision model
              </button>
              {visionNote && <div>{visionNote}</div>}
              <div className="break-all">Library data: {system.data_dir}</div>
            </>
          )}
        </div>
      </aside>
      {view === "story" ? (
        <StoryStudio />
      ) : (
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-10 border-b border-border bg-background/90 px-6 py-4 backdrop-blur">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative min-w-56 flex-1">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input id="library-search" className="pl-9" placeholder="Search titles, notes, tags" value={query} onChange={(event) => setQuery(event.target.value)} />
            </div>
            <select
              className="h-9 rounded-md border border-border bg-background px-2 text-sm"
              value={sort}
              onChange={(event) => setSort(event.target.value)}
              aria-label="Sort"
            >
              <option value="imported">Recently imported</option>
              <option value="title">Title</option>
              <option value="duration">Duration</option>
              <option value="size">File size</option>
              <option value="taken">Date taken</option>
            </select>
          </div>
          <form
            className="mt-3 flex flex-wrap gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              void importFolder()
            }}
          >
            <Input
              className="min-w-64 flex-1"
              placeholder="Folder to import, for example D:\Videos"
              value={folder}
              onChange={(event) => setFolder(event.target.value)}
              aria-label="Folder to import"
            />
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                void pickFolder().then((selected) => {
                  if (selected) setFolder(selected)
                  else if (!("__TAURI_INTERNALS__" in window)) {
                    setError("Paste a folder path here. Browse opens a folder picker in the desktop window.")
                  }
                })
              }}
            >
              <FolderOpen className="h-4 w-4" />
              Browse
            </Button>
            <Button type="submit" disabled={!folder.trim() || engine !== "ready" || job?.status === "running"}>
              Import
            </Button>
          </form>
          {job && (
            <div className="mt-3">
              <div className="mb-1 flex justify-between text-xs text-muted-foreground">
                <span>{job.message || job.status}</span>
                <span>
                  {processed}/{job.total || "…"}
                </span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-secondary">
                <div className="h-full bg-primary transition-all" style={{ width: `${job.status === "done" ? 100 : progress}%` }} />
              </div>
            </div>
          )}
        </header>
        <section className="px-6 py-5">
          <div className="mb-4 flex items-baseline justify-between">
            <h1 className="font-serif text-3xl">{heading}</h1>
            <p className="text-sm text-muted-foreground">{total} {total === 1 ? "video" : "videos"}</p>
          </div>
          {error && <p className="mb-4 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm text-destructive">{error}</p>}
          {engine === "down" && (
            <p className="mb-4 text-sm text-muted-foreground">The library engine is still starting, or it stopped. It listens on 127.0.0.1:8765.</p>
          )}
          {loading && engine === "ready" ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading the library
            </div>
          ) : videos.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border px-6 py-16 text-center">
              <p className="font-serif text-2xl">This shelf is empty</p>
              <p className="mx-auto mt-2 max-w-md text-sm text-muted-foreground">
                Import a folder of videos. Files stay where they are. Thumbnails and the catalog are stored in the library data folder, outside this project.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-4">
              {videos.map((video) => (
                <VideoCard key={video.id} video={video} onOpen={setSelected} />
              ))}
            </div>
          )}
          {videos.length > 0 && (
            <p className="mt-6 text-xs text-muted-foreground">
              Showing {videos.length} of {total}. Largest file here is {formatBytes(Math.max(...videos.map((video) => video.size_bytes)))}.
            </p>
          )}
        </section>
      </main>
      )}
      <PlayerDialog
        video={selected}
        albums={albums}
        onClose={() => setSelected(null)}
        onChanged={(next) => {
          if (!next) {
            setSelected(null)
            setFilter((current) => ({ ...current }))
            return
          }
          setSelected(next)
          setVideos((current) => current.map((item) => (item.id === next.id ? next : item)))
          void refreshLists()
        }}
      />
    </div>
  )
}

function FilterButton({ active, children, onClick }: { active: boolean; children: ReactNode; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm ${active ? "bg-accent text-foreground" : "text-muted-foreground hover:bg-accent/60 hover:text-foreground"}`}
    >
      {children}
    </button>
  )
}
