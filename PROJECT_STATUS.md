# Project Status — Video Album

Last updated: 2026-12-16

## Progress

The app is a local web library with a video-to-PDF storybook studio. Open `http://localhost:1420` while the API is on `http://127.0.0.1:8765`.

- Existing videos, albums, tags, and favorites in `D:\VideoAlbumData\videoalbum.sqlite3` are still there.
- Story projects, moments, and PDF export history are new tables in that same database.
- Extracted frames and PDFs are under `D:\VideoAlbumData\storybooks`. Source videos are not copied.
- A sample project named Pattern study was made from `D:\VideoAlbumData\samples\pattern.mp4`. It can be reopened from Storybook.

## What was verified

- Pytest: the earlier library checks, plus scene sampling, near-duplicate removal, caption and order edits, highlight-count changes, all four templates in portrait and landscape, PDF page counts, and proof the source file was not modified.
- Browser: Storybook search, analysis of the sample clip (6 samples, 5 near-duplicates removed), caption editing, the Travel Journal template, a 4-page PDF that opens and contains the caption, the download link, reopening the project, and the light theme.
- The latest sample PDF is `D:\VideoAlbumData\storybooks\1\exports\12.pdf`. The passage is titled “A Rainbow of Colors.” The typed caption “Color bars” is still there. The story does not list file length or picture size.
- Book-detail checks: five editorial tests passed, including a route that fills the four fields from a saved note and does not read the picture. Pattern study was opened in the browser and still shows the title “Pattern study,” the caption “Color bars,” and the new review controls. Its text was not regenerated. The library still has 726 videos.

## Decisions

- The supported product is the browser app. The Tauri shell is still in the repo and is not required.
- Analysis uses one FFmpeg pass, OpenCV scene and quality measures, and a 64-bit difference hash. Every video yields at most 100 frames, one every 2 seconds. Labels stay technical: representative, scene change, clearer frame, usable exposure.
- FFmpeg's log is read while it runs, so a phone clip cannot stall the extractor the way the first `IMG_9921` pass did.
- If the video file and analysis profile are unchanged, a later run reuses the saved frames.
- Import and analysis share one job slot so only one FFmpeg task runs.
- PDFs are drawn with ReportLab. Photographs are fitted without stretching. Windows Georgia and Segoe UI are embedded when those files are present.
- Ollama on this machine has `moondream:latest`, `qwen2.5:3b`, and `gemma3:270m`. Vision stays on Moondream. Story writer is set to `qwen2.5:3b`. A blank Story writer prefers Qwen when it is installed, and otherwise uses `gemma3:270m`. Nothing is downloaded.
- Moondream is asked one short question per frame. Changing the writer does not read the frames again.
- Before prose, the notes are arranged into a plan: order, scene changes, recurring words, and which notes are too thin to expand. A draft is kept only when it stays inside that plan. Metaphor and praise are discarded.
- Compared on the same notes: Gemma took about 10 seconds and 354 MB, and none of its drafts were kept. Qwen took about 70–90 seconds and 2.5 GB (about 686 MB of that in video memory). On the color-bar note Qwen wrote “a mesmerizing rainbow effect,” which was rejected. On three shape notes Qwen kept lines such as “A gray field features a prominent blue rectangle positioned squarely in the center,” and its introduction was rejected for adding “beauty” and “harmony.”
- The default writing style is Elegant Photo Essay and the default length is Detailed. Chapter titles come from the picture, for example “A Rainbow of Colors,” rather than “Chapter 1 · 0:01.” Text context is limited to 4096 tokens.
- Editing a title, introduction, chapter, caption, or photograph story locks that text. Rewrite skips locked text. **Retry vision** asks Moondream again.
- Book details are a separate step. **Suggest book details** writes only the title, subtitle, introduction, and closing from saved vision notes, using the same plan and the same rejection of mood and repetition. The first suggestion can read a frame that has no note. Regenerating does not. **Use these details** locks those four fields before the essay is written. Existing storybooks are left as they are until that step is used.

## Known issues

- A uniform clip such as the color-bar sample collapses to one highlight. A video with real scene changes keeps more frames. The automated two-scene clip covers that case.
- The storybook video list searches the library and shows 30 matches at a time.
- FastAPI's test client warns that Starlette wants `httpx2`. Tests pass with the installed `httpx`.
- `qwen2.5:3b` writes cleaner paraphrases than `gemma3:270m`, and it is much slower. A thin note still does not become a 100-word essay, because the extra words Qwen adds are often mood rather than something the frame showed.
- A color-bar frame does not support a long story. The writer stops instead of padding it. The shapes test, a green field with a red circle and the scenes after it, is what checks a real change of picture.
- Sampling still starts at the beginning of the video: at most 100 frames, one every 2 seconds, so a long video’s later minutes are not sampled.
- The first Moondream call loads the model on CPU and can take about half a minute for one frame. Frames are not analyzed in parallel.
