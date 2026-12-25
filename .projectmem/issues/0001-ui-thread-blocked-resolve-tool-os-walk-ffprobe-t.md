# #0001 UI thread blocked: resolve_tool os.walk, ffprobe/tesseract/exiftool/yt-dlp subprocess.run, self-test, portable ZIP run in GUI slots

- 2026-11-09T15:49:30Z `issue`: UI thread blocked: resolve_tool os.walk, ffprobe/tesseract/exiftool/yt-dlp subprocess.run, self-test, portable ZIP run in GUI slots [core_engine.py:450]
- 2026-12-25T21:23:49Z `fix`: Moved resolve_tool caching+bounded walk, GPU/media probe, OCR, EXIF, cookie extract, self-test, portable ZIP, nvidia-smi to async QThreads; test/test_core_audit.py passes
