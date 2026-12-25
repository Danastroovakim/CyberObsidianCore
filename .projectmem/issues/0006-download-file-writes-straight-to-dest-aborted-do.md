# #0006 _download_file writes straight to dest; aborted download leaves broken exe/ggml-base.bin treated as installed

- 2026-11-09T15:49:30Z `issue`: _download_file writes straight to dest; aborted download leaves broken exe/ggml-base.bin treated as installed [core_engine.py:556]
- 2026-12-25T21:23:50Z `fix`: Atomic .part downloads with Content-Length check and os.replace, temp zip cleanup in finally, is_tool_complete model validation and 1-click Real-ESRGAN repair
