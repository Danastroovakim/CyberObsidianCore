# Graph Report - CyberObsidianCore  (2026-12-26)

## Corpus Check
- 10 files · ~23,559 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 5 file(s) not represented in the graph (top: (none) 4, .toml 1)

## Summary
- 413 nodes · 918 edges · 22 communities (10 shown, 12 thin omitted)
- Extraction: 94% EXTRACTED · 6% INFERRED · 0% AMBIGUOUS · INFERRED: 57 edges (avg confidence: 0.88)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `e43307f9`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- core_engine.py
- CyberObsidianMainWindow
- UltimateDownloaderModule
- BootstrapperDialog
- CyberGaugeWidget
- LocalAILabModule
- MediaStudioModule
- UniversalConverterModule
- AsyncTaskWorker
- main.py
- import_pymupdf
- draw_obsidian_crystal
- BatchProcessEngine
- FramelessTitleBar
- create_cyber_app_icon
- ui_cyber_widgets.py
- _GpuTelemetryWorker

## God Nodes (most connected - your core abstractions)
1. `CyberObsidianMainWindow` - 36 edges
2. `resolve_tool()` - 36 edges
3. `LocalAILabModule` - 34 edges
4. `MediaStudioModule` - 34 edges
5. `UniversalConverterModule` - 32 edges
6. `TaskSpec` - 24 edges
7. `BootstrapperDialog` - 22 edges
8. `HoloCard` - 22 edges
9. `get_bin_dir()` - 22 edges
10. `BatchProcessEngine` - 21 edges

## Surprising Connections (you probably didn't know these)
- `CyberObsidianMainWindow` --uses--> `UltimateDownloaderModule`  [INFERRED]
  main.py → mod_downloader.py
- `LocalAILabModule` --uses--> `OutputDirectoryManager`  [INFERRED]
  mod_ai_lab.py → core_engine.py
- `UniversalConverterModule` --uses--> `OutputDirectoryManager`  [INFERRED]
  mod_converter.py → core_engine.py
- `CyberObsidianMainWindow` --uses--> `MediaStudioModule`  [INFERRED]
  main.py → mod_studio.py
- `CyberObsidianMainWindow` --uses--> `FramelessTitleBar`  [INFERRED]
  main.py → ui_cyber_widgets.py

## Import Cycles
- None detected.

## Communities (22 total, 12 thin omitted)

### Community 0 - "core_engine.py"
Cohesion: 0.10
Nodes (24): _bounded_walk_find(), bundle_portable_distribution(), copy_tool_with_companions(), detect_gpu_encoders(), detect_gpu_vendors(), find_realesrgan_models_dir(), get_base_dir(), get_bin_dir() (+16 more)

### Community 1 - "CyberObsidianMainWindow"
Cohesion: 0.06
Nodes (5): CyberObsidianMainWindow, make_line_icon(), DropZoneBanner, HoloCard, OutputDirectoryBar

### Community 2 - "UltimateDownloaderModule"
Cohesion: 0.08
Nodes (11): build_cookie_cli_args(), CookieAssistantDialog, _CookieExtractWorker, find_running_browser_exe(), get_runtime_cookie_copy_path(), get_universal_cached_cookies_path(), gracefully_close_browser(), _matches_browser_proc() (+3 more)

### Community 3 - "BootstrapperDialog"
Cohesion: 0.07
Nodes (5): BootstrapperDialog, _PortableBundleWorker, _SelfTestWorker, _ToolsScanWorker, NeonProgressBar

### Community 4 - "CyberGaugeWidget"
Cohesion: 0.15
Nodes (3): animate_widget_fade_in(), CyberGaugeWidget, CyberWaveformHUD

### Community 5 - "LocalAILabModule"
Cohesion: 0.09
Nodes (4): TaskSpec, LocalAILabModule, dl_job(), native_img_job()

### Community 6 - "MediaStudioModule"
Cohesion: 0.11
Nodes (3): _GpuProbeWorker, _MediaProbeWorker, MediaStudioModule

### Community 9 - "AsyncTaskWorker"
Cohesion: 0.10
Nodes (4): AsyncTaskWorker, AutoBootstrapperThread, _decode_console_bytes(), RegexStreamParser

### Community 12 - "import_pymupdf"
Cohesion: 0.13
Nodes (6): import_pymupdf(), _OcrWorker, _ExifInspectWorker, native_doc_job(), native_pdf_job(), clean_metadata_job()

### Community 16 - "create_cyber_app_icon"
Cohesion: 0.25
Nodes (4): main(), apply_obsidian_palette(), create_cyber_app_icon(), make_window_ctrl_icon()

## Knowledge Gaps
- **12 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `CyberObsidianMainWindow` connect `CyberObsidianMainWindow` to `UltimateDownloaderModule`, `BootstrapperDialog`, `MediaStudioModule`, `main.py`, `BatchProcessEngine`, `FramelessTitleBar`, `create_cyber_app_icon`?**
  _High betweenness centrality (0.117) - this node is a cross-community bridge._
- **Are the 7 inferred relationships involving `CyberObsidianMainWindow` (e.g. with `UltimateDownloaderModule` and `MediaStudioModule`) actually correct?**
  _`CyberObsidianMainWindow` has 7 INFERRED edges - model-reasoned connections that need verification._
- **Should `core_engine.py` be split into smaller, more focused modules?**
  _Cohesion score 0.09941944847605225 - nodes in this community are weakly interconnected._
- **Why does `MediaStudioModule` connect `MediaStudioModule` to `CyberObsidianMainWindow`, `main.py`, `LocalAILabModule`?**
  _High betweenness centrality (0.111) - this node is a cross-community bridge._
- **Are the 4 inferred relationships involving `LocalAILabModule` (e.g. with `BatchProcessEngine` and `OutputDirectoryManager`) actually correct?**
  _`LocalAILabModule` has 4 INFERRED edges - model-reasoned connections that need verification._
- **Should `CyberObsidianMainWindow` be split into smaller, more focused modules?**
  _Cohesion score 0.06382978723404255 - nodes in this community are weakly interconnected._
- **Why does `UniversalConverterModule` connect `UniversalConverterModule` to `CyberObsidianMainWindow`, `LocalAILabModule`, `main.py`, `import_pymupdf`, `BatchProcessEngine`?**
  _High betweenness centrality (0.093) - this node is a cross-community bridge._