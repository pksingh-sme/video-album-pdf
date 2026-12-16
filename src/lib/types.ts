export type Tag = { id: number; name: string; count: number }

export type Video = {
  id: number
  path: string
  filename: string
  title: string
  description: string
  duration: number
  width: number
  height: number
  video_codec: string
  audio_codec: string
  size_bytes: number
  bitrate: number
  taken_at: string | null
  imported_at: string
  brightness: number
  accent_color: string
  favorite: boolean
  ai_description: string
  ai_mode: string
  probe_error: string
  missing: boolean
  tags: Tag[]
  album_ids: number[]
  thumbnail_url: string | null
}

export type Album = {
  id: number
  name: string
  description: string
  video_count: number
  cover_video_id: number | null
}

export type Job = {
  id: string
  kind: string
  status: string
  total: number
  done: number
  skipped: number
  failed: number
  message: string
}

export type SystemInfo = {
  data_dir: string
  ffmpeg_path: string | null
  ffprobe_path: string | null
  ffmpeg_version: string
  qsv: { available: boolean; tested: boolean; detail: string }
  ollama: {
    reachable: boolean
    models: string[]
    configured_model: string
    detail: string
    vision_models: string[]
    active_vision_model: string
    vision_detail: string
  }
}

export type Settings = {
  data_dir: string
  ollama_url: string
  ollama_model: string
  vision_model: string
  writer_model: string
}

export type MomentReading = {
  source: string
  model: string
  subject: string
  summary: string
  confidence: string
}

export type StoryNarrative = {
  source: string
  model: string
  note: string
  text: string
  chapters: { title: string; opening?: string; moment_ids: number[]; locked?: boolean }[]
}

export type Moment = {
  id: number
  storybook_id: number
  timestamp: number
  scene_index: number
  width: number
  height: number
  sharpness: number
  brightness: number
  scene_change: boolean
  reasons: string[]
  group_size: number
  score: number
  selected: boolean
  position: number
  caption: string
  caption_locked: boolean
  essay_title: string
  essay_body: string
  title_locked: boolean
  story_locked: boolean
  comparison_note: string
  is_cover: boolean
  image_url: string
  reading: MomentReading | null
}

export type Storybook = {
  id: number
  video_id: number
  video_title: string
  video_missing: boolean
  duration: number
  width: number
  height: number
  filename: string
  taken_at: string | null
  title: string
  subtitle: string
  description: string
  closing: string
  writing_style: string
  writing_length: string
  title_locked: boolean
  subtitle_locked: boolean
  intro_locked: boolean
  closing_locked: boolean
  details_state: string
  details_note: string
  template: string
  page_size: string
  quality: string
  highlight_count: number
  profile: string
  status: string
  duplicates_removed: number
  sample_count: number
  analysis_note: string
  moments: Moment[]
  narrative: StoryNarrative | null
  updated_at: string
}

export type StoryExport = {
  id: number
  storybook_id: number
  template: string
  page_size: string
  quality: string
  page_count: number
  file_url: string
}
