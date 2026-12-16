# Video Album

A local video library and photo-story studio. It runs in the browser on this computer. Videos stay where they are. The catalog, thumbnails, extracted frames, and PDFs live in `D:\VideoAlbumData`.

## What you can do

- Import a folder. Files already in the library are skipped, and the original files are never copied or changed.
- Browse, search, favorite, tag, and group videos into albums.
- Play a video from its original path.
- Ask a local Ollama model for a short description. A vision-capable model can see frames. Other models get a metadata note. The app does not download models.
- Turn a video into a photo story: look through the whole video, drop near-duplicates, choose a balanced set of highlights, edit the sequence, and export a PDF.

## Run the web app

Two terminals, from `D:\project\VideoAlbum`:

```powershell
npm run backend
```

```powershell
npm run dev
```

Open `http://localhost:1420`. Paste a folder path to import. The library engine listens only on `http://127.0.0.1:8765`.

## Make a storybook

1. Choose **Storybook** in the sidebar.
2. Search for a video already in the library.
3. Pick Quick, Balanced, or Detailed analysis, and how many highlights you want (6, 10, 15, 20, or any number from 1 to 40). Analysis looks at the beginning, middle, and end. The highlight count chooses among the candidates it found. It does not stop the search after the opening.
4. Review the frames. Timestamps, scene numbers, and labels such as “Representative” and “Scene change” describe the picture. Sharpness and exposure are quality signals, not proof that an event happened.
5. Keep, remove, reorder, and caption the frames. Star one frame to use it on the cover.
6. Choose a design: Cinematic Story, Travel Journal, Minimal Photo Book, or Contact Sheet. Choose A4 portrait or landscape, and screen or print quality.
7. Choose a writing style and length. The default is Elegant Photo Essay, Detailed. The other styles are Travel Magazine, Cinematic Narrative, Personal Memories, Nature & Discovery, and Documentary.
8. A new project suggests the title, subtitle, introduction, and closing after analysis. **Suggest book details** does the same for a project you already have. The first time, it reads any frame that has no note. **Regenerate details** does not look at the pictures again. Edit the four fields, or unlock one and regenerate it. **Use these details** locks them. Drafts that add mood or repeat the note are discarded. Leave Story writer blank to use `qwen2.5:3b` when it is installed, otherwise `gemma3:270m`. Nothing is downloaded.
9. **Write the story** writes the chapters and photograph text. If the book details are still in review, they are locked first so the story keeps them. Leave Vision model blank to use `moondream:latest`. `gemma3:270m` cannot see pictures. Rewriting the essay does not analyze the pictures again.
10. Edit the title, subtitle, introduction, chapter title, chapter opening, photograph story, or caption. Editing locks that text. **Rewrite the writing**, **Rewrite chapter**, and **Rewrite** run again without replacing locked text. **Retry vision** asks Moondream again. **Unlock** allows the next rewrite to replace that text.
11. The paper preview updates as you edit. **Render PDF** writes a cover, introduction, chapter opening, photograph pages, and a closing page. Download it, or reopen the project later and change it.

Frames and PDFs are stored under `D:\VideoAlbumData\storybooks`. Deleting a project removes those generated files only. The source video stays put.

Analysis runs one video at a time and can be cancelled. Candidate frames are cached separately from the highlight choice. Analyzing the same file again with the same profile reuses those candidates. Changing the highlight count, the writing style, or the story writer does not read the video again. Only the selected highlights are sent to Moondream.

## Local descriptions

Ollama must already be running on this computer. Picture notes use `moondream:latest`. Essay drafts prefer `qwen2.5:3b`. `gemma3:270m` is the fallback when Qwen is not installed. The Ollama URL has to stay on localhost. Nothing is downloaded.

## Prerequisites already on this machine

- Node.js 24 and npm 11
- Python 3.12.10 at `C:\Users\pksin\AppData\Local\Programs\Python\Python312\python.exe`
- FFmpeg and FFprobe 9.1 (WinGet full build)
- Optional: Ollama, currently with `moondream:latest`, `qwen2.5:3b`, and `gemma3:270m`

Do not reinstall those tools. The project virtualenv is `backend\.venv`, created from the existing Python 3.12 install. PDF pages are drawn with ReportLab and the Windows Georgia and Segoe UI fonts.

## Tests

From `D:\project\VideoAlbum`:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend\tests -q
```

The tests generate clips with FFmpeg, including a four-minute clip whose important picture is at the end. They check import, playback, albums, full-duration sampling, near-duplicate removal, highlight reuse, storybook edits, and PDF page size for every template. They check that `gemma3:270m` is refused for images, that invented essay drafts are discarded, that locked captions survive a rewrite, and that a three-shape clip becomes an essay with Moondream. Personal videos are not used. The tests set `VIDEOALBUM_NO_VISION_AUTO=1` except the shapes essay, which asks Moondream to look at the selected frames.

## Project layout

| Path | Role |
| --- | --- |
| `src` | React, TypeScript, Tailwind |
| `backend` | FastAPI, SQLite, FFmpeg, OpenCV, Pillow, ReportLab |
| `src-tauri` | Optional desktop shell. The browser app does not need it. |
| `D:\VideoAlbumData` | Database, thumbnails, story frames, PDFs, and logs. Not source. |

## Rebuild the Python environment

Only if `backend\.venv` is missing. This does not change the system Python.

```powershell
& "C:\Users\pksin\AppData\Local\Programs\Python\Python312\python.exe" -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```
