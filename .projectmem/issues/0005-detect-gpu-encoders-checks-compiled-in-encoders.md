# #0005 detect_gpu_encoders checks compiled-in encoders, not hardware; NVENC auto-selected on non-NVIDIA machines

- 2026-11-09T15:49:30Z `issue`: detect_gpu_encoders checks compiled-in encoders, not hardware; NVENC auto-selected on non-NVIDIA machines [core_engine.py:153]
- 2026-12-25T21:23:50Z `fix`: Added EnumDisplayDevicesW GPU vendor check + 1-frame FFmpeg hardware encoder probe in background worker; verified NVENC h264/hevc only on RTX 3060 Ti
