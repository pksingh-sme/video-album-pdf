import type { Album, Job, Settings, Storybook, StoryExport, SystemInfo, Tag, Video } from "./types"

export const API_ORIGIN = "http://127.0.0.1:8765"

export function mediaUrl(path: string | null | undefined): string | null {
  if (!path) return null
  return `${API_ORIGIN}${path}`
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_ORIGIN}${path}`, {
    ...init,
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers || {}),
    },
  })
  if (!response.ok) {
    let detail = response.statusText
    try {
      const body = await response.json()
      if (typeof body.detail === "string") detail = body.detail
    } catch {
      /* the body was not JSON */
    }
    throw new Error(detail || `Request failed (${response.status})`)
  }
  if (response.status === 204) return undefined as T
  const text = await response.text()
  return (text ? JSON.parse(text) : undefined) as T
}

export const api = {
  health: () => request<{ status: string; ffmpeg: boolean; ffprobe: boolean }>("/api/health"),
  system: () => request<SystemInfo>("/api/system"),
  settings: () => request<Settings>("/api/settings"),
  saveSettings: (body: Partial<Pick<Settings, "ollama_url" | "ollama_model" | "vision_model" | "writer_model">>) =>
    request<Settings>("/api/settings", { method: "PUT", body: JSON.stringify(body) }),
  videos: (params: Record<string, string | number | boolean | undefined>) => {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== "" && value !== false) query.set(key, String(value))
    })
    const suffix = query.toString() ? `?${query}` : ""
    return request<{ items: Video[]; total: number }>(`/api/videos${suffix}`)
  },
  video: (id: number) => request<Video>(`/api/videos/${id}`),
  updateVideo: (id: number, body: { title?: string; description?: string; favorite?: boolean }) =>
    request<Video>(`/api/videos/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  removeVideo: (id: number) => request<{ removed: boolean; source_kept: string }>(`/api/videos/${id}`, { method: "DELETE" }),
  describe: (id: number) => request<{ description: string; mode: string; model: string }>(`/api/videos/${id}/describe`, { method: "POST" }),
  addTag: (id: number, name: string) => request<Video>(`/api/videos/${id}/tags`, { method: "POST", body: JSON.stringify({ name }) }),
  removeTag: (id: number, tagId: number) => request<Video>(`/api/videos/${id}/tags/${tagId}`, { method: "DELETE" }),
  tags: () => request<Tag[]>("/api/tags"),
  albums: () => request<Album[]>("/api/albums"),
  createAlbum: (name: string) => request<Album>("/api/albums", { method: "POST", body: JSON.stringify({ name, description: "" }) }),
  deleteAlbum: (id: number) => request<{ removed: boolean }>(`/api/albums/${id}`, { method: "DELETE" }),
  addToAlbum: (albumId: number, videoId: number) =>
    request<Album>(`/api/albums/${albumId}/videos`, { method: "POST", body: JSON.stringify({ video_id: videoId }) }),
  removeFromAlbum: (albumId: number, videoId: number) =>
    request<Album>(`/api/albums/${albumId}/videos/${videoId}`, { method: "DELETE" }),
  importFolder: (path: string) => request<Job>("/api/import", { method: "POST", body: JSON.stringify({ path }) }),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  cancelJob: (id: string) => request<Job>(`/api/jobs/${id}/cancel`, { method: "POST" }),
  storybooks: () => request<Storybook[]>("/api/storybooks"),
  storybook: (id: number) => request<Storybook>(`/api/storybooks/${id}`),
  createStorybook: (body: { video_id: number; title: string; profile: string; highlight_count: number }) =>
    request<Storybook>("/api/storybooks", { method: "POST", body: JSON.stringify(body) }),
  updateStorybook: (
    id: number,
    body: Partial<
      Pick<
        Storybook,
        | "title"
        | "subtitle"
        | "description"
        | "closing"
        | "writing_style"
        | "writing_length"
        | "title_locked"
        | "subtitle_locked"
        | "intro_locked"
        | "closing_locked"
        | "template"
        | "page_size"
        | "quality"
        | "highlight_count"
        | "profile"
      >
    >,
  ) => request<Storybook>(`/api/storybooks/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  updateChapter: (id: number, index: number, body: { title?: string; opening?: string; locked?: boolean }) =>
    request<Storybook>(`/api/storybooks/${id}/chapters/${index}`, { method: "PATCH", body: JSON.stringify(body) }),
  rewriteStory: (id: number, body: { moment_id?: number; chapter_index?: number }) =>
    request<Job>(`/api/storybooks/${id}/rewrite`, { method: "POST", body: JSON.stringify(body) }),
  deleteStorybook: (id: number) => request<{ removed: boolean }>(`/api/storybooks/${id}`, { method: "DELETE" }),
  analyzeStorybook: (id: number) => request<Job>(`/api/storybooks/${id}/analyze`, { method: "POST" }),
  narrateStorybook: (id: number) => request<Job>(`/api/storybooks/${id}/narrate`, { method: "POST" }),
  suggestBookDetails: (id: number, readIfMissing: boolean, fields?: string[]) =>
    request<Job>(`/api/storybooks/${id}/details`, {
      method: "POST",
      body: JSON.stringify({ read_if_missing: readIfMissing, ...(fields && fields.length ? { fields } : {}) }),
    }),
  approveBookDetails: (id: number) => request<Storybook>(`/api/storybooks/${id}/details/approve`, { method: "POST" }),
  rereadMoment: (id: number) => request<Storybook>(`/api/moments/${id}/reread`, { method: "POST" }),
  testVision: () => request<{ ok: boolean; model: string; detail: string; observation: string }>("/api/vision/test", { method: "POST" }),
  updateMoment: (
    id: number,
    body: { caption?: string; caption_locked?: boolean; essay_title?: string; essay_body?: string; story_locked?: boolean; selected?: boolean; is_cover?: boolean },
  ) =>
    request<Storybook>(`/api/moments/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  reorderMoments: (storybookId: number, momentIds: number[]) =>
    request<Storybook>(`/api/storybooks/${storybookId}/reorder`, { method: "POST", body: JSON.stringify({ moment_ids: momentIds }) }),
  renderStorybook: (id: number) => request<StoryExport>(`/api/storybooks/${id}/render`, { method: "POST" }),
}

export async function pickFolder(): Promise<string | null> {
  if (!("__TAURI_INTERNALS__" in window)) return null
  const { open } = await import("@tauri-apps/plugin-dialog")
  const selected = await open({ directory: true, multiple: false, title: "Choose a folder of videos" })
  return typeof selected === "string" ? selected : null
}
