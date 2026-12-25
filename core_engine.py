# -*- coding: utf-8 -*-
"""
core_engine.py — Системное ядро CyberObsidian Core 6.0.
Управление внешними CLI-утилитами, фоновой очередью задач и аппаратным детектированием GPU.
"""

import os
import sys
import re
import glob
import json
import shutil
import ctypes
import zipfile
import threading
import urllib.request
import subprocess
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Callable, Tuple

import psutil
from PySide6.QtCore import QObject, Signal, QThread, QMutex, QMutexLocker

APP_VERSION = "6.0"

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
HIGH_PRIORITY_CLASS = 0x00000080 if sys.platform == "win32" else 0

_TOOL_CACHE_LOCK = threading.Lock()
_TOOL_CACHE: Dict[str, Optional[str]] = {}
_SKIP_WALK_DIRS = frozenset({
    "node_modules", ".git", "__pycache__", "site-packages", "locales",
    "resources", "cache", "code cache", "gpucache", "crashpad", "temp", "tmp",
})


def import_pymupdf():
    """Импорт PyMuPDF без FutureWarning о депрекации имени fitz."""
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def invalidate_tool_cache(tool_key: Optional[str] = None):
    with _TOOL_CACHE_LOCK:
        if tool_key is None:
            _TOOL_CACHE.clear()
        else:
            _TOOL_CACHE.pop(tool_key, None)


def is_admin() -> bool:
    if sys.platform != "win32":
        return os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def elevate_to_admin():
    if sys.platform == "win32" and not is_admin():
        executable = sys.executable
        args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
        params = " ".join([f'"{arg}"' for arg in args])
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
        if int(rc) > 32:
            sys.exit(0)


def get_base_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def refresh_system_path_from_registry():
    if sys.platform != "win32":
        return
    try:
        import winreg
        paths = []
        for hive, subkey in [
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ]:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "Path")
                    if val:
                        paths.append(os.path.expandvars(val))
            except OSError:
                pass
        if paths:
            cur = os.environ.get("PATH", "")
            combined = os.pathsep.join(paths + [cur])
            seen = set()
            clean_list = []
            for p in combined.split(os.pathsep):
                p_norm = p.strip()
                if p_norm and p_norm.lower() not in seen:
                    seen.add(p_norm.lower())
                    clean_list.append(p_norm)
            os.environ["PATH"] = os.pathsep.join(clean_list)
    except Exception:
        pass
    invalidate_tool_cache()


def get_bin_dir() -> str:
    bin_path = os.path.normpath(os.path.join(get_base_dir(), "bin"))
    os.makedirs(bin_path, exist_ok=True)
    current_path = os.environ.get("PATH", "")
    parts_low = [p.strip().lower() for p in current_path.split(os.pathsep) if p.strip()]
    if bin_path.lower() not in parts_low:
        os.environ["PATH"] = f"{bin_path}{os.pathsep}{current_path}"
    return bin_path


def heal_realesrgan_models(bin_dir: Optional[str] = None):
    """
    Переносит файлы моделей (.param и парные/realesr* .bin) из корня ./bin
    в подпапку ./bin/models, не затрагивая ggml-*.bin (модели Whisper).
    Не удаляет исходник, если целевой файл пуст или поврежден.
    """
    if not bin_dir:
        bin_dir = get_bin_dir()
    if not os.path.isdir(bin_dir):
        return
    models_dir = os.path.join(bin_dir, "models")
    try:
        entries = os.listdir(bin_dir)
    except OSError:
        return

    param_stems = {
        os.path.splitext(f)[0].lower()
        for f in entries
        if f.lower().endswith(".param") and os.path.isfile(os.path.join(bin_dir, f))
    }
    has_realesr_bins = any(
        f.lower().startswith("realesr") and f.lower().endswith(".bin")
        and os.path.isfile(os.path.join(bin_dir, f))
        for f in entries
    )
    if not param_stems and not has_realesr_bins:
        return

    os.makedirs(models_dir, exist_ok=True)
    for fname in entries:
        fpath = os.path.join(bin_dir, fname)
        if not os.path.isfile(fpath):
            continue
        low = fname.lower()
        stem, ext = os.path.splitext(low)
        if ext == ".param" or (ext == ".bin" and (stem in param_stems or stem.startswith("realesr"))):
            dest = os.path.join(models_dir, fname)
            try:
                src_size = os.path.getsize(fpath)
                if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                    os.remove(fpath)
                elif src_size > 0:
                    if os.path.isfile(dest):
                        os.remove(dest)
                    shutil.move(fpath, dest)
            except OSError:
                pass


def find_realesrgan_models_dir(exe_path: Optional[str] = None) -> str:
    """Возвращает каталог models/ рядом с exe или в ./bin/models (при наличии весов)."""
    candidates = []
    if exe_path:
        exe_dir = os.path.dirname(os.path.abspath(exe_path))
        heal_realesrgan_models(exe_dir)
        candidates.append(os.path.join(exe_dir, "models"))
    bin_dir = get_bin_dir()
    heal_realesrgan_models(bin_dir)
    bin_models = os.path.join(bin_dir, "models")
    if bin_models not in candidates:
        candidates.append(bin_models)

    for cand in candidates:
        if os.path.isdir(cand):
            try:
                if any(f.lower().endswith(".param") for f in os.listdir(cand)):
                    return cand
            except OSError:
                pass
    return candidates[0] if candidates else bin_models


def has_valid_ncnn_model(models_dir: str, model_stem: str) -> bool:
    """Проверяет наличие непустой пары <model_stem>.param и <model_stem>.bin."""
    p_param = os.path.join(models_dir, f"{model_stem}.param")
    p_bin = os.path.join(models_dir, f"{model_stem}.bin")
    try:
        return (
            os.path.isfile(p_param) and os.path.getsize(p_param) > 0
            and os.path.isfile(p_bin) and os.path.getsize(p_bin) > 0
        )
    except OSError:
        return False


def is_tool_complete(tool_key: str, path: Optional[str]) -> Tuple[bool, str]:
    """Проверяет, что утилита не только найдена, но и укомплектована необходимыми весами/DLL."""
    if not path or not os.path.isfile(path):
        return False, "Не найдено"
    try:
        if os.path.getsize(path) == 0:
            return False, "Пустой исполняемый файл"
    except OSError:
        return False, "Файл недоступен"

    if tool_key == "realesrgan-ncnn-vulkan":
        models_dir = find_realesrgan_models_dir(path)
        if not os.path.isdir(models_dir):
            return False, "Отсутствует папка models/"
        try:
            files = os.listdir(models_dir)
        except OSError:
            return False, "Нет доступа к папке models/"
        param_stems = [
            os.path.splitext(f)[0]
            for f in files
            if f.lower().endswith(".param") and os.path.getsize(os.path.join(models_dir, f)) > 0
        ]
        if not any(has_valid_ncnn_model(models_dir, stem) for stem in param_stems):
            return False, "Нет рабочих пар .param/.bin в models/"

    elif tool_key == "whisper-cli":
        bin_dir = get_bin_dir()
        exe_dir = os.path.dirname(os.path.abspath(path))
        has_model = False
        for d in {bin_dir, exe_dir}:
            if os.path.isdir(d):
                try:
                    if any(
                        f.lower().startswith("ggml-") and f.lower().endswith(".bin")
                        and os.path.getsize(os.path.join(d, f)) > 1_000_000
                        for f in os.listdir(d)
                    ):
                        has_model = True
                        break
                except OSError:
                    pass
        if not has_model:
            return False, "Нет файла модели ggml-*.bin"

    elif tool_key == "7z":
        exe_dir = os.path.dirname(os.path.abspath(path))
        if os.path.abspath(exe_dir).lower() == os.path.abspath(get_bin_dir()).lower():
            if not os.path.isfile(os.path.join(exe_dir, "7z.dll")):
                return False, "Отсутствует 7z.dll рядом с 7z.exe"

    return True, ""


def _decode_console_bytes(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        if sys.platform == "win32":
            try:
                return raw.decode("mbcs")
            except Exception:
                pass
        return raw.decode("utf-8", errors="replace")


class OutputDirectoryManager:
    """Глобальный маршрутизатор каталога сохранения результатов."""
    use_custom_dir: bool = False
    custom_dir_path: str = os.path.normpath(
        os.path.join(os.path.expanduser("~"), "Downloads", "CyberObsidian_Output")
    )

    @classmethod
    def resolve_output_path(cls, input_path: str, suffix_with_ext: str) -> str:
        norm_in = os.path.normpath(input_path)
        base_name = os.path.splitext(os.path.basename(norm_in))[0]
        out_filename = f"{base_name}{suffix_with_ext}"

        if cls.use_custom_dir and cls.custom_dir_path.strip():
            target_dir = os.path.normpath(cls.custom_dir_path.strip())
            os.makedirs(target_dir, exist_ok=True)
            return os.path.normpath(os.path.join(target_dir, out_filename))
        source_dir = os.path.dirname(os.path.abspath(norm_in))
        return os.path.normpath(os.path.join(source_dir, out_filename))

    @classmethod
    def resolve_output_dir(cls, fallback_input_path: str = "") -> str:
        if cls.use_custom_dir and cls.custom_dir_path.strip():
            target_dir = os.path.normpath(cls.custom_dir_path.strip())
            os.makedirs(target_dir, exist_ok=True)
            return target_dir
        if fallback_input_path:
            return os.path.dirname(os.path.abspath(os.path.normpath(fallback_input_path)))
        target_dir = os.path.normpath(cls.custom_dir_path)
        os.makedirs(target_dir, exist_ok=True)
        return target_dir


def detect_gpu_vendors() -> Dict[str, bool]:
    """Мгновенно определяет установленные GPU-адаптеры Windows без запуска подпроцессов."""
    vendors = {"nvidia": False, "amd": False, "intel": False}
    if sys.platform != "win32":
        return vendors
    try:
        class _DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32),
                ("DeviceName", ctypes.c_wchar * 32),
                ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", ctypes.c_uint32),
                ("DeviceID", ctypes.c_wchar * 128),
                ("DeviceKey", ctypes.c_wchar * 128),
            ]

        dd = _DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        idx = 0
        while ctypes.windll.user32.EnumDisplayDevicesW(None, idx, ctypes.byref(dd), 0):
            s = (dd.DeviceString or "").lower()
            if "nvidia" in s:
                vendors["nvidia"] = True
            if "amd" in s or "radeon" in s:
                vendors["amd"] = True
            if "intel" in s:
                vendors["intel"] = True
            idx += 1
    except Exception:
        pass
    return vendors


def _probe_ffmpeg_encoder(ffmpeg_bin: str, encoder: str) -> bool:
    """Проверяет реальную работоспособность аппаратного энкодера кодированием 1 черного кадра."""
    try:
        proc = subprocess.run(
            [
                ffmpeg_bin, "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.04",
                "-frames:v", "1", "-c:v", encoder, "-f", "null", "-",
            ],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=4,
        )
        return proc.returncode == 0
    except Exception:
        return False


def detect_gpu_encoders(probe_hardware: bool = True) -> Dict[str, List[str]]:
    """
    Возвращает словарь доступных видеоэнкодеров.
    Если probe_hardware=True, проверяет установленные GPU и тестирует каждый энкодер на железе.
    """
    encoders: Dict[str, List[str]] = {
        "CPU (Software)": ["libx264", "libx265", "libsvtav1", "libvpx-vp9"],
        "NVIDIA NVENC": [],
        "AMD AMF": [],
        "Intel QSV": [],
    }
    ffmpeg_bin = resolve_tool("ffmpeg")
    if not ffmpeg_bin:
        return encoders

    vendors = detect_gpu_vendors()
    if probe_hardware and sys.platform == "win32" and not any(vendors.values()):
        return encoders

    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=6,
        )
        out = proc.stdout or ""
    except Exception:
        return encoders

    candidates = [
        ("nvidia", "NVIDIA NVENC", ["h264_nvenc", "hevc_nvenc", "av1_nvenc"]),
        ("amd", "AMD AMF", ["h264_amf", "hevc_amf", "av1_amf"]),
        ("intel", "Intel QSV", ["h264_qsv", "hevc_qsv", "av1_qsv"]),
    ]
    for vendor_key, family_name, enc_list in candidates:
        if sys.platform == "win32" and not vendors.get(vendor_key, False):
            continue
        for enc in enc_list:
            if enc not in out:
                continue
            if not probe_hardware or _probe_ffmpeg_encoder(ffmpeg_bin, enc):
                encoders[family_name].append(enc)

    return encoders


TOOL_REGISTRY: Dict[str, Dict[str, str]] = {
    "ffmpeg": {
        "name": "FFmpeg",
        "exe": "ffmpeg.exe",
        "winget_id": "Gyan.FFmpeg",
        "direct_url": "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        "size_hint": "~85 МБ (Portable ZIP)",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Кодирование и обработка видео и аудио",
    },
    "ffprobe": {
        "name": "FFprobe",
        "exe": "ffprobe.exe",
        "winget_id": "Gyan.FFmpeg",
        "direct_url": "",
        "size_hint": "Входит в архив FFmpeg",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Анализ метаданных и потоков медиафайлов",
    },
    "yt-dlp": {
        "name": "yt-dlp",
        "exe": "yt-dlp.exe",
        "winget_id": "yt-dlp.yt-dlp",
        "direct_url": "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
        "size_hint": "~16 МБ (EXE)",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Загрузка видео и аудио с внешних сервисов",
    },
    "aria2c": {
        "name": "Aria2c",
        "exe": "aria2c.exe",
        "winget_id": "aria2.aria2",
        "direct_url": "https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip",
        "size_hint": "~5 МБ (Portable ZIP)",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Многопоточный загрузчик для yt-dlp",
    },
    "pandoc": {
        "name": "Pandoc",
        "exe": "pandoc.exe",
        "winget_id": "JohnMacFarlane.Pandoc",
        "direct_url": "https://github.com/jgm/pandoc/releases/download/3.6.3/pandoc-3.6.3-windows-x86_64.zip",
        "size_hint": "~38 МБ (Portable ZIP)",
        "fast_portable": "true",
        "builtin_fallback": "true",
        "desc": "Конвертер текстовых и размеченных документов",
    },
    "soffice": {
        "name": "LibreOffice Headless",
        "exe": "soffice.exe",
        "winget_id": "TheDocumentFoundation.LibreOffice",
        "direct_url": "",
        "size_hint": "~350 МБ (опционально)",
        "fast_portable": "false",
        "builtin_fallback": "true",
        "desc": "Офисная конвертация документов (есть встроенный движок)",
    },
    "magick": {
        "name": "ImageMagick",
        "exe": "magick.exe",
        "winget_id": "ImageMagick.ImageMagick",
        "direct_url": "",
        "size_hint": "~30 МБ (опционально)",
        "fast_portable": "false",
        "builtin_fallback": "true",
        "desc": "Обработка растровой графики (есть встроенный Pillow)",
    },
    "7z": {
        "name": "7-Zip CLI",
        "exe": "7z.exe",
        "winget_id": "7zip.7zip",
        "direct_url": "",
        "size_hint": "~2 МБ (WinGet)",
        "fast_portable": "true",
        "builtin_fallback": "true",
        "desc": "Архивы 7z/RAR/AES-256 (ZIP и TAR.GZ работают встроенно)",
    },
    "exiftool": {
        "name": "ExifTool",
        "exe": "exiftool.exe",
        "winget_id": "OliverBetz.ExifTool",
        "direct_url": "",
        "size_hint": "~8 МБ (WinGet)",
        "fast_portable": "true",
        "builtin_fallback": "true",
        "desc": "Чтение и очистка метаданных EXIF/XMP",
    },
    "qpdf": {
        "name": "QPDF",
        "exe": "qpdf.exe",
        "winget_id": "QPDF.QPDF",
        "github_repo": "qpdf/qpdf",
        "github_asset_keyword": "mingw64.zip",
        "direct_url": "",
        "size_hint": "~12 МБ (опционально)",
        "fast_portable": "true",
        "builtin_fallback": "true",
        "desc": "Операции с PDF (есть встроенный PyMuPDF)",
    },
    "gswin64c": {
        "name": "Ghostscript",
        "exe": "gswin64c.exe",
        "winget_id": "ArtifexSoftware.GhostScript.AGPL",
        "github_repo": "ArtifexSoftware/ghostpdl-downloads",
        "github_asset_keyword": "w64.exe",
        "direct_url": "",
        "size_hint": "~45 МБ (опционально)",
        "fast_portable": "false",
        "builtin_fallback": "true",
        "desc": "Глубокое сжатие PDF по профилям /screen /ebook /printer",
    },
    "tesseract": {
        "name": "Tesseract OCR",
        "exe": "tesseract.exe",
        "winget_id": "UB-Mannheim.TesseractOCR",
        "direct_url": "",
        "size_hint": "~40 МБ (WinGet)",
        "fast_portable": "false",
        "builtin_fallback": "false",
        "desc": "Оптическое распознавание текста с изображений и сканов",
    },
    "whisper-cli": {
        "name": "Whisper.cpp CLI",
        "exe": "whisper-cli.exe",
        "winget_id": "",
        "github_repo": "ggml-org/whisper.cpp",
        "github_asset_keyword": "whisper-bin-x64.zip",
        "direct_url": "https://github.com/ggml-org/whisper.cpp/releases/download/v1.7.4/whisper-bin-x64.zip",
        "size_hint": "~8 МБ + модель 142 МБ",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Локальная транскрибация речи в SRT/TXT",
    },
    "realesrgan-ncnn-vulkan": {
        "name": "Real-ESRGAN Vulkan",
        "exe": "realesrgan-ncnn-vulkan.exe",
        "winget_id": "",
        "direct_url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip",
        "size_hint": "~45 МБ (ZIP с моделями)",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "GPU-апскейл изображений и видео через Vulkan",
    },
    "upscayl-bin": {
        "name": "Upscayl-NCNN",
        "exe": "upscayl-bin.exe",
        "winget_id": "",
        "github_repo": "upscayl/upscayl-ncnn",
        "github_asset_keyword": "windows.zip",
        "direct_url": "https://github.com/upscayl/upscayl-ncnn/releases/download/20251207-174704/upscayl-bin-20251207-174704-windows.zip",
        "size_hint": "~2.3 МБ (Portable ZIP)",
        "fast_portable": "true",
        "builtin_fallback": "false",
        "desc": "Движок Vulkan для кастомных NCNN-моделей",
    },
}

WILDCARD_WINDOWS_PATTERNS = [
    r"C:\Program Files\qpdf*\bin\qpdf.exe",
    r"C:\Program Files (x86)\qpdf*\bin\qpdf.exe",
    r"C:\Program Files\gs\gs*\bin\gswin64c.exe",
    r"C:\Program Files (x86)\gs\gs*\bin\gswin32c.exe",
    r"C:\Program Files\ImageMagick*\magick.exe",
    r"C:\Program Files\7-Zip*\7z.exe",
    r"C:\Program Files (x86)\7-Zip*\7z.exe",
    r"C:\Program Files\LibreOffice*\program\soffice.exe",
    r"C:\Program Files\Tesseract-OCR*\tesseract.exe",
    r"C:\Program Files\Pandoc*\pandoc.exe",
]


def resolve_github_asset_url(repo: str, keyword: str, fallback_url: str = "") -> str:
    api_url = f"https://api.github.com/repos/{repo}/releases?per_page=12"
    try:
        req = urllib.request.Request(
            api_url,
            headers={
                "User-Agent": f"CyberObsidianCore/{APP_VERSION}",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            releases = json.loads(resp.read().decode("utf-8", errors="replace"))
            for rel in releases:
                for asset in rel.get("assets", []):
                    name = asset.get("name", "").lower()
                    if keyword.lower() in name:
                        return asset.get("browser_download_url", "")
    except Exception:
        pass
    return fallback_url


def _heal_7zip_in_bin(bin_dir: str):
    """Копирует недостающую 7z.dll в ./bin из Program Files. Никогда не удаляет файлы пользователя."""
    local_7z = os.path.join(bin_dir, "7z.exe")
    local_dll = os.path.join(bin_dir, "7z.dll")
    if os.path.isfile(local_7z) and not os.path.isfile(local_dll):
        for prog_dir in (r"C:\Program Files\7-Zip", r"C:\Program Files (x86)\7-Zip"):
            sys_dll = os.path.join(prog_dir, "7z.dll")
            if os.path.isfile(sys_dll):
                try:
                    shutil.copy2(sys_dll, local_dll)
                    return
                except OSError:
                    pass


def copy_tool_with_companions(src_exe: str, bin_dir: str):
    exe_name = os.path.basename(src_exe).lower()
    src_dir = os.path.dirname(os.path.abspath(src_exe))

    if exe_name in ("soffice.exe", "tesseract.exe", "gswin64c.exe", "magick.exe", "qpdf.exe"):
        return
    if exe_name == "exiftool.exe" and os.path.isdir(os.path.join(src_dir, "exiftool_files")):
        return

    dest_exe = os.path.join(bin_dir, os.path.basename(src_exe))
    if os.path.abspath(src_exe).lower() != os.path.abspath(dest_exe).lower():
        shutil.copy2(src_exe, dest_exe)

    if exe_name == "7z.exe":
        dll_src = os.path.join(src_dir, "7z.dll")
        if os.path.isfile(dll_src):
            shutil.copy2(dll_src, os.path.join(bin_dir, "7z.dll"))


def _bounded_walk_find(root_dir: str, target_low: str, max_depth: int = 4) -> Optional[str]:
    if not os.path.isdir(root_dir):
        return None
    base_depth = root_dir.rstrip("\\/").count(os.sep)
    for root, dirs, files in os.walk(root_dir):
        for f in files:
            if f.lower() == target_low:
                return os.path.normpath(os.path.join(root, f))
        cur_depth = root.rstrip("\\/").count(os.sep) - base_depth
        if cur_depth >= max_depth:
            dirs[:] = []
        else:
            dirs[:] = [d for d in dirs if d.lower() not in _SKIP_WALK_DIRS]
    return None


def resolve_tool(tool_key: str, use_cache: bool = True) -> Optional[str]:
    if use_cache:
        with _TOOL_CACHE_LOCK:
            if tool_key in _TOOL_CACHE:
                cached = _TOOL_CACHE[tool_key]
                if cached is None or os.path.isfile(cached):
                    return cached

    bin_dir = get_bin_dir()
    if tool_key == "7z":
        _heal_7zip_in_bin(bin_dir)
    elif tool_key in ("realesrgan-ncnn-vulkan", "upscayl-bin"):
        heal_realesrgan_models(bin_dir)

    info = TOOL_REGISTRY.get(tool_key, {})
    exe_name = info.get("exe", f"{tool_key}.exe" if sys.platform == "win32" else tool_key)
    found: Optional[str] = None

    local_candidate = os.path.join(bin_dir, exe_name)
    if os.path.isfile(local_candidate):
        if tool_key != "7z" or os.path.isfile(os.path.join(bin_dir, "7z.dll")):
            found = os.path.normpath(local_candidate)

    if not found:
        which_candidate = shutil.which(tool_key) or shutil.which(exe_name)
        if which_candidate:
            if tool_key != "7z" or os.path.abspath(os.path.dirname(which_candidate)).lower() != os.path.abspath(bin_dir).lower() or os.path.isfile(os.path.join(bin_dir, "7z.dll")):
                found = os.path.normpath(which_candidate)

    if not found and tool_key == "whisper-cli":
        for alt in ("whisper-cli.exe", "main.exe", "whisper.exe", "faster-whisper-xxl.exe"):
            alt_local = os.path.join(bin_dir, alt)
            if os.path.isfile(alt_local):
                found = os.path.normpath(alt_local)
                break
            alt_which = shutil.which(alt)
            if alt_which:
                found = os.path.normpath(alt_which)
                break

    if not found and tool_key == "gswin64c":
        for alt in ("gswin64c.exe", "gswin32c.exe", "gs.exe", "gs"):
            alt_local = os.path.join(bin_dir, alt)
            if os.path.isfile(alt_local):
                found = os.path.normpath(alt_local)
                break
            alt_which = shutil.which(alt)
            if alt_which:
                found = os.path.normpath(alt_which)
                break

    if not found and sys.platform == "win32":
        for pattern in WILDCARD_WINDOWS_PATTERNS:
            if os.path.basename(pattern).lower() == exe_name.lower() or (
                tool_key == "gswin64c" and "gswin" in os.path.basename(pattern).lower()
            ):
                matches = sorted(glob.glob(pattern), reverse=True)
                if matches and os.path.isfile(matches[0]):
                    found = os.path.normpath(matches[0])
                    break

    if not found and sys.platform == "win32":
        winget_links = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links")
        link_candidate = os.path.join(winget_links, exe_name)
        if os.path.isfile(link_candidate):
            found = os.path.normpath(link_candidate)

    if not found and sys.platform == "win32":
        exe_low = exe_name.lower()
        for root_env in (
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs"),
            os.path.expandvars(r"%USERPROFILE%\scoop\apps"),
        ):
            found = _bounded_walk_find(root_env, exe_low, max_depth=4)
            if found:
                break

    with _TOOL_CACHE_LOCK:
        _TOOL_CACHE[tool_key] = found
    return found


def verify_tool_works(tool_key: str) -> Tuple[bool, str]:
    path = resolve_tool(tool_key, use_cache=False)
    if not path:
        return False, "Не установлен"

    complete, issue = is_tool_complete(tool_key, path)
    if not complete:
        return False, issue

    test_args = {
        "ffmpeg": ["-version"],
        "ffprobe": ["-version"],
        "yt-dlp": ["--version"],
        "aria2c": ["--version"],
        "pandoc": ["--version"],
        "7z": ["i"],
        "exiftool": ["-ver"],
        "qpdf": ["--version"],
        "gswin64c": ["--version"],
        "tesseract": ["--version"],
        "whisper-cli": ["-h"],
        "realesrgan-ncnn-vulkan": ["-h"],
        "upscayl-bin": ["-h"],
        "magick": ["-version"],
        "soffice": ["--version"],
    }.get(tool_key, ["--version"])

    try:
        proc = subprocess.run(
            [path] + test_args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=6,
        )
        out_combined = (proc.stdout + "\n" + proc.stderr).strip()
        unsigned_rc = proc.returncode & 0xFFFFFFFF

        if unsigned_rc in (0xC0000135, 0xC0000142, 0xC0000005, 0xC000007B, 0xC0000409):
            return False, f"Ошибка запуска / нет DLL (0x{unsigned_rc:08X})"
        if proc.returncode != 0 and not out_combined:
            return False, f"Процесс завершился с кодом {proc.returncode}"
        if "can't load" in out_combined.lower() or "missing" in out_combined.lower():
            return False, f"Ошибка DLL: {out_combined[:60]}"

        first_line = out_combined.splitlines()[0] if out_combined else "OK"
        return True, f"ОК ({first_line[:45]})"
    except Exception as exc:
        return False, f"Ошибка запуска: {exc}"


def get_tools_status() -> Dict[str, Tuple[bool, str]]:
    refresh_system_path_from_registry()
    bin_dir = get_bin_dir()
    _heal_7zip_in_bin(bin_dir)
    heal_realesrgan_models(bin_dir)
    status: Dict[str, Tuple[bool, str]] = {}
    for key, info in TOOL_REGISTRY.items():
        path = resolve_tool(key, use_cache=False)
        if path:
            ok_complete, reason = is_tool_complete(key, path)
            if ok_complete:
                status[key] = (True, path)
            else:
                status[key] = (False, f"Требуется переустановка ({reason}): {path}")
        elif info.get("builtin_fallback") == "true":
            status[key] = (False, "Встроенный движок Python")
        else:
            status[key] = (False, "Не установлено")
    return status


WINGET_CODE_HINTS = {
    2147942432: "Пакет уже установлен или файлы заняты системой (0x80070020)",
    2316632107: "Пакет уже установлен и не требует обновления (0x8A15002B)",
    2316632084: "Пакет не найден в источнике WinGet (0x8A150014)",
    2316632067: "Пакет уже установлен (NO_APPLICABLE_INSTALLER)",
}


class AutoBootstrapperThread(QThread):
    progress_signal = Signal(int, str)
    log_signal = Signal(str)
    finished_signal = Signal(dict)

    def __init__(self, target_keys: List[str], force_reinstall: bool = False, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.target_keys = list(target_keys)
        self.force_reinstall = force_reinstall
        self._abort = False
        self._proc_lock = threading.Lock()
        self._current_proc: Optional[subprocess.Popen] = None

    def request_abort(self):
        self._abort = True
        with self._proc_lock:
            proc = self._current_proc
        if proc is not None and proc.poll() is None:
            try:
                parent = psutil.Process(proc.pid)
                for ch in parent.children(recursive=True):
                    try:
                        ch.kill()
                    except Exception:
                        pass
                parent.kill()
            except Exception:
                pass

    def _download_file(self, url: str, dest: str, label: str):
        """Атомарная загрузка файла через временный .part с проверкой Content-Length."""
        tmp_path = f"{dest}.part"
        req = urllib.request.Request(url, headers={"User-Agent": f"CyberObsidianCore/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as response, open(tmp_path, "wb") as out_file:
                total = int(response.info().get("Content-Length", 0) or 0)
                downloaded = 0
                chunk_size = 65536
                while True:
                    if self._abort:
                        raise InterruptedError("Загрузка остановлена пользователем")
                    chunk = response.read(chunk_size)
                    if not chunk:
                        break
                    out_file.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = int(downloaded * 100 / total)
                        self.progress_signal.emit(
                            pct, f"Скачивание {label}: {pct}% ({downloaded / 1048576:.1f} / {total / 1048576:.1f} МБ)"
                        )
            if total > 0 and downloaded < total:
                raise IOError(f"Неполная загрузка {label}: {downloaded}/{total} байт")
            os.replace(tmp_path, dest)
        except Exception:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

    def _run_cancellable_proc(self, cmd: List[str], timeout_sec: int = 180) -> int:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        with self._proc_lock:
            self._current_proc = proc
            already_aborted = self._abort
        if already_aborted:
            self.request_abort()
        try:
            return proc.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            self.request_abort()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            return -1
        finally:
            with self._proc_lock:
                if self._current_proc is proc:
                    self._current_proc = None

    def _run_winget_streamed(self, winget_id: str, name: str) -> int:
        cmd = [
            "winget", "install", "--id", winget_id,
            "--silent", "--disable-interactivity",
            "--accept-package-agreements", "--accept-source-agreements",
        ]
        self.log_signal.emit(f"[WINGET] $ {' '.join(cmd)}")

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            bufsize=0,
            creationflags=CREATE_NO_WINDOW,
        )
        with self._proc_lock:
            self._current_proc = proc
            already_aborted = self._abort
        if already_aborted:
            self.request_abort()

        byte_buf = b""
        try:
            while True:
                if self._abort:
                    break
                chunk = proc.stdout.read(4096) if proc.stdout else b""
                if not chunk:
                    if byte_buf:
                        line = _decode_console_bytes(byte_buf).strip()
                        if len(line) > 3 and line not in ("-", "\\", "|", "/"):
                            self.log_signal.emit(f"  [winget] {line}")
                    break
                byte_buf += chunk
                while True:
                    idx_r = byte_buf.find(b"\r")
                    idx_n = byte_buf.find(b"\n")
                    if idx_r == -1 and idx_n == -1:
                        break
                    pos = idx_n if idx_r == -1 else (idx_r if idx_n == -1 else min(idx_r, idx_n))
                    raw_line = byte_buf[:pos]
                    byte_buf = byte_buf[pos + 1:]
                    line = _decode_console_bytes(raw_line).strip()
                    if len(line) > 3 and line not in ("-", "\\", "|", "/"):
                        self.log_signal.emit(f"  [winget] {line}")
                        self.progress_signal.emit(50, f"{name}: {line[:55]}")
        finally:
            if proc.stdout:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            try:
                rc = proc.wait(timeout=10)
            except Exception:
                proc.kill()
                rc = -1
            with self._proc_lock:
                if self._current_proc is proc:
                    self._current_proc = None
        return rc

    def _extract_zip_to_bin(self, zip_path: str, bin_dir: str, tool_key: str):
        models_dir = os.path.join(bin_dir, "models")
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                if self._abort:
                    raise InterruptedError("Распаковка остановлена пользователем")
                norm_member = member.replace("\\", "/")
                if norm_member.endswith("/"):
                    continue
                filename = os.path.basename(norm_member)
                if not filename:
                    continue
                low_name = filename.lower()
                if not low_name.endswith((".exe", ".dll", ".bin", ".param")):
                    continue
                if tool_key == "whisper-cli" and low_name.startswith("test-"):
                    continue

                is_model_asset = (
                    "/models/" in f"/{norm_member.lower()}"
                    or (tool_key in ("realesrgan-ncnn-vulkan", "upscayl-bin") and low_name.endswith((".bin", ".param")))
                )
                if is_model_asset:
                    os.makedirs(models_dir, exist_ok=True)
                    target_path = os.path.join(models_dir, filename)
                else:
                    target_path = os.path.join(bin_dir, filename)

                tmp_target = f"{target_path}.part"
                try:
                    with zf.open(member) as source, open(tmp_target, "wb") as target:
                        shutil.copyfileobj(source, target)
                    os.replace(tmp_target, target_path)
                except Exception:
                    if os.path.isfile(tmp_target):
                        try:
                            os.remove(tmp_target)
                        except OSError:
                            pass
                    raise

        if tool_key == "whisper-cli":
            main_exe = os.path.join(bin_dir, "main.exe")
            wh_exe = os.path.join(bin_dir, "whisper-cli.exe")
            if os.path.isfile(main_exe) and not os.path.isfile(wh_exe):
                shutil.copy2(main_exe, wh_exe)

    def run(self):
        bin_dir = get_bin_dir()
        refresh_system_path_from_registry()
        heal_realesrgan_models(bin_dir)
        total_tools = max(1, len(self.target_keys))

        for idx, key in enumerate(self.target_keys):
            if self._abort:
                self.log_signal.emit("[STOP] Установка остановлена пользователем.")
                break

            existing = resolve_tool(key, use_cache=False)
            complete, reason = is_tool_complete(key, existing)
            info = TOOL_REGISTRY.get(key, {})
            name = info.get("name", key)
            base_pct = int((idx / total_tools) * 100)

            if existing and complete and not self.force_reinstall:
                self.log_signal.emit(f"[OK] {name} уже установлен: {existing}")
                self.progress_signal.emit(base_pct, f"{name} активен")
                continue

            if existing and not complete:
                self.log_signal.emit(f"\n[REPAIR] Восстановление {name}: {reason}...")
            else:
                self.log_signal.emit(f"\n[INSTALL] Развертывание {name} ({info.get('size_hint', '')})...")
            self.progress_signal.emit(base_pct, f"Установка {name}...")

            # Если для whisper-cli уже есть рабочий бинарник и не хватает только модели — докачиваем только модель
            if key == "whisper-cli" and existing and not complete and not self.force_reinstall:
                model_dest = os.path.join(bin_dir, "ggml-base.bin")
                try:
                    self.log_signal.emit("[WHISPER] Скачивание модели ggml-base.bin (~142 МБ)...")
                    model_url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin"
                    self._download_file(model_url, model_dest, "ggml-base.bin")
                    invalidate_tool_cache(key)
                    self.log_signal.emit(f"[OK] Модель Whisper установлена: {model_dest}")
                    continue
                except Exception as exc:
                    if self._abort:
                        break
                    self.log_signal.emit(f"[ERROR] Не удалось скачать ggml-base.bin: {exc}")
                    continue

            direct_url = info.get("direct_url", "")
            gh_repo = info.get("github_repo", "")
            gh_kw = info.get("github_asset_keyword", "")
            if gh_repo and gh_kw:
                self.log_signal.emit(f"[GITHUB] Поиск релиза {gh_repo} ({gh_kw})...")
                resolved_url = resolve_github_asset_url(gh_repo, gh_kw, fallback_url=direct_url)
                if resolved_url:
                    direct_url = resolved_url
                    self.log_signal.emit(f"[GITHUB] Найден релиз: {direct_url}")

            winget_id = info.get("winget_id", "")

            if direct_url:
                try:
                    if direct_url.endswith(".zip"):
                        tmp_zip = os.path.join(bin_dir, f"{key}_temp.zip")
                        try:
                            self._download_file(direct_url, tmp_zip, name)
                            self.log_signal.emit(f"[UNPACK] Распаковка {name} в ./bin...")
                            self._extract_zip_to_bin(tmp_zip, bin_dir, key)
                        finally:
                            if os.path.isfile(tmp_zip):
                                try:
                                    os.remove(tmp_zip)
                                except OSError:
                                    pass

                        if key == "whisper-cli":
                            model_dest = os.path.join(bin_dir, "ggml-base.bin")
                            if not os.path.isfile(model_dest) or os.path.getsize(model_dest) < 1_000_000:
                                self.log_signal.emit("[WHISPER] Скачивание модели ggml-base.bin (~142 МБ)...")
                                model_url = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin"
                                self._download_file(model_url, model_dest, "ggml-base.bin")

                        invalidate_tool_cache(key)
                        if resolve_tool(key, use_cache=False):
                            self.log_signal.emit(f"[OK] {name} установлен в ./bin")
                            continue

                    elif direct_url.endswith(".exe"):
                        if key == "gswin64c":
                            tmp_installer = os.path.join(bin_dir, "gs_setup_w64.exe")
                            try:
                                self._download_file(direct_url, tmp_installer, name)
                                sz_bin = resolve_tool("7z")
                                if sz_bin and not self._abort:
                                    self.log_signal.emit("[UNPACK] Извлечение Ghostscript через 7-Zip в ./bin...")
                                    self._run_cancellable_proc(
                                        [sz_bin, "e", tmp_installer, f"-o{bin_dir}", "gswin64c.exe", "gsdll64.dll", "-r", "-y"],
                                        timeout_sec=120,
                                    )
                                invalidate_tool_cache("gswin64c")
                                if not resolve_tool("gswin64c", use_cache=False) and not self._abort:
                                    self.log_signal.emit("[SETUP] Тихая установка Ghostscript (/S)...")
                                    self._run_cancellable_proc([tmp_installer, "/S"], timeout_sec=180)
                            finally:
                                if os.path.isfile(tmp_installer):
                                    try:
                                        os.remove(tmp_installer)
                                    except OSError:
                                        pass
                            refresh_system_path_from_registry()
                            if resolve_tool(key, use_cache=False):
                                self.log_signal.emit(f"[OK] {name} готов к работе")
                                continue
                        else:
                            dest_exe = os.path.join(bin_dir, info["exe"])
                            self._download_file(direct_url, dest_exe, name)
                            invalidate_tool_cache(key)
                            self.log_signal.emit(f"[OK] {name} сохранен в ./bin")
                            continue
                except Exception as exc:
                    if self._abort:
                        break
                    self.log_signal.emit(f"[WARN] Прямая загрузка {name} не удалась ({exc}), пробуем WinGet...")

            if winget_id and shutil.which("winget") and not self._abort:
                try:
                    rc = self._run_winget_streamed(winget_id, name)
                    unsigned_rc = rc & 0xFFFFFFFF
                    refresh_system_path_from_registry()
                    resolved = resolve_tool(key, use_cache=False)

                    if resolved and os.path.isfile(resolved):
                        try:
                            copy_tool_with_companions(resolved, bin_dir)
                        except OSError:
                            pass
                        ok_work, test_msg = verify_tool_works(key)
                        self.log_signal.emit(f"[OK] {name} подключен: {resolved} -> {test_msg}")
                    else:
                        hint = WINGET_CODE_HINTS.get(unsigned_rc, f"код {unsigned_rc}")
                        self.log_signal.emit(f"[INFO] Статус WinGet для {name}: {hint}")
                except Exception as exc:
                    self.log_signal.emit(f"[ERROR] Ошибка WinGet для {name}: {exc}")

        status = get_tools_status()
        self.progress_signal.emit(100, "Установка завершена." if not self._abort else "Установка остановлена.")
        self.finished_signal.emit(status)


def bundle_portable_distribution(
    target_zip_path: str,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> Tuple[bool, str]:
    try:
        base_dir = get_base_dir()
        bin_dir = get_bin_dir()
        heal_realesrgan_models(bin_dir)

        for k in ("ffmpeg", "ffprobe", "yt-dlp", "aria2c", "pandoc", "7z"):
            found = resolve_tool(k)
            if found and os.path.isfile(found):
                try:
                    copy_tool_with_companions(found, bin_dir)
                except OSError:
                    pass

        entries: List[Tuple[str, str]] = []
        exe_candidate = os.path.join(base_dir, "CyberObsidianCore.exe")
        if os.path.isfile(exe_candidate):
            entries.append((exe_candidate, "CyberObsidianCore/CyberObsidianCore.exe"))
        for fname in os.listdir(base_dir):
            if fname.endswith((".py", ".ico")):
                entries.append((os.path.join(base_dir, fname), f"CyberObsidianCore/{fname}"))
        for root, _, files in os.walk(bin_dir):
            for f in files:
                low = f.lower()
                if (
                    ("cookies" in low and low.endswith(".txt"))
                    or low.endswith((".part", ".tmp", ".bak"))
                    or low.endswith("_temp.zip")
                ):
                    continue
                full_p = os.path.join(root, f)
                rel_p = os.path.relpath(full_p, base_dir).replace("\\", "/")
                entries.append((full_p, f"CyberObsidianCore/{rel_p}"))

        total = max(1, len(entries))
        with zipfile.ZipFile(target_zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for idx, (src_p, arc_p) in enumerate(entries, start=1):
                if progress_cb:
                    progress_cb((idx / total) * 100.0, f"Упаковка: {os.path.basename(src_p)}")
                zf.write(src_p, arc_p)

        return True, f"Портативный архив создан: {target_zip_path}"
    except Exception as exc:
        return False, str(exc)


@dataclass
class TaskSpec:
    task_id: str
    title: str
    module_name: str
    commands: List[List[str]] = field(default_factory=list)
    working_dir: str = ""
    output_path: str = ""
    expected_duration_sec: float = 0.0
    native_callable: Optional[Callable[[Callable[[float, str], None]], str]] = None
    post_callback: Optional[Callable[[bool, str], None]] = None
    metadata: Dict[str, str] = field(default_factory=dict)


class RegexStreamParser:
    RE_FFMPEG_DUR = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2})\.(\d{2})")
    RE_FFMPEG_TIME = re.compile(r"time=\s*(\d{2}):(\d{2}):(\d{2})\.(\d{2})")
    RE_FFMPEG_FPS = re.compile(r"fps=\s*([\d\.]+)")
    RE_FFMPEG_SPEED = re.compile(r"speed=\s*([\d\.]+)x")
    RE_FFMPEG_BITRATE = re.compile(r"bitrate=\s*([\d\.]+\s*\w+/s)")

    RE_YTDLP_PCT = re.compile(
        r"\[download\]\s+([\d\.]+)%\s+of\s+~?([\d\.]+\w+)\s+at\s+([\d\.]+\w+/s)\s+ETA\s+([\d:]+)"
    )
    RE_YTDLP_SIMPLE = re.compile(r"\[download\]\s+([\d\.]+)%")
    RE_ARIA2C = re.compile(
        r"\[#[0-9a-fA-F]+\s+[^\(\)]+\(([\d\.]+)%\)\s+CN:\d+\s+DL:([^\s]+)(?:\s+ETA:([^\]]+))?\]"
    )
    RE_ESRGAN_PCT = re.compile(r"^(\d+(?:[.,]\d+)?)%$")

    def __init__(self, initial_duration: float = 0.0):
        self.duration_sec = initial_duration

    @staticmethod
    def hms_to_sec(h: str, m: str, s: str, cs: str) -> float:
        return int(h) * 3600 + int(m) * 60 + int(s) + int(cs) / 100.0

    def parse_line(self, line: str) -> Optional[Tuple[float, str]]:
        if self.duration_sec <= 0:
            m_dur = self.RE_FFMPEG_DUR.search(line)
            if m_dur:
                self.duration_sec = self.hms_to_sec(*m_dur.groups())

        m_time = self.RE_FFMPEG_TIME.search(line)
        if m_time:
            cur_sec = self.hms_to_sec(*m_time.groups())
            pct = min(99.9, (cur_sec / self.duration_sec) * 100.0) if self.duration_sec > 0 else 50.0
            fps_m = self.RE_FFMPEG_FPS.search(line)
            spd_m = self.RE_FFMPEG_SPEED.search(line)
            br_m = self.RE_FFMPEG_BITRATE.search(line)

            fps_str = f"{fps_m.group(1)} FPS" if fps_m else ""
            spd_val = float(spd_m.group(1)) if spd_m and float(spd_m.group(1)) > 0 else 0.0
            spd_str = f"{spd_val:.2f}x" if spd_val > 0 else ""
            br_str = br_m.group(1) if br_m else ""

            eta_str = ""
            if self.duration_sec > cur_sec and spd_val > 0:
                rem_sec = int((self.duration_sec - cur_sec) / spd_val)
                eta_str = f"ETA {rem_sec // 60:02d}:{rem_sec % 60:02d}"

            metrics = " | ".join(filter(None, [fps_str, spd_str, br_str, eta_str]))
            return pct, metrics or f"Обработка: {cur_sec:.1f} с"

        m_yt = self.RE_YTDLP_PCT.search(line)
        if m_yt:
            pct = float(m_yt.group(1))
            size_s, speed_s, eta_s = m_yt.group(2), m_yt.group(3), m_yt.group(4)
            return pct, f"{size_s} | {speed_s} | ETA {eta_s}"

        m_aria = self.RE_ARIA2C.search(line)
        if m_aria:
            pct = float(m_aria.group(1))
            dl_s = m_aria.group(2)
            eta_s = m_aria.group(3) or "--:--"
            return pct, f"Aria2c | {dl_s}/s | ETA {eta_s}"

        m_yts = self.RE_YTDLP_SIMPLE.search(line)
        if m_yts:
            return float(m_yts.group(1)), "Загрузка потока..."

        m_esr = self.RE_ESRGAN_PCT.match(line.strip())
        if m_esr:
            pct_str = m_esr.group(1).replace(",", ".")
            return min(99.9, float(pct_str)), f"Апскейл GPU: {pct_str}%"

        return None


class AsyncTaskWorker(QThread):
    task_started = Signal(str, str)
    task_progress = Signal(str, float, str)
    task_log = Signal(str, str)
    task_finished = Signal(str, bool, str, str)

    def __init__(self, spec: TaskSpec, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.spec = spec
        self._active_pid: Optional[int] = None
        self._cancelled = False
        self._paused = False
        self._mutex = QMutex()

    def _mask_arg(self, arg: str, is_7z_cmd: bool = False) -> str:
        s = str(arg)
        pwd = self.spec.metadata.get("pwd")
        if pwd and s == f"-p{pwd}":
            return "-p***"
        if is_7z_cmd and s.startswith("-p") and len(s) > 2:
            return "-p***"
        return f'"{s}"' if " " in s else s

    def get_formatted_command(self) -> str:
        if self.spec.native_callable and not self.spec.commands:
            return f"[Python] {self.spec.title}"
        cmds = []
        for c in self.spec.commands:
            is_7z = bool(c) and os.path.basename(str(c[0])).lower().startswith("7z")
            cmds.append(" ".join([self._mask_arg(arg, is_7z_cmd=is_7z) for arg in c]))
        return " && ".join(cmds)

    def pause_process(self):
        with QMutexLocker(self._mutex):
            if self._active_pid and not self._paused:
                try:
                    parent = psutil.Process(self._active_pid)
                    for child in parent.children(recursive=True):
                        try:
                            child.suspend()
                        except Exception:
                            pass
                    parent.suspend()
                    self._paused = True
                    self.task_log.emit(self.spec.task_id, "[SYSTEM] Процесс приостановлен.")
                except Exception as exc:
                    self.task_log.emit(self.spec.task_id, f"[WARN] Ошибка паузы: {exc}")

    def resume_process(self):
        with QMutexLocker(self._mutex):
            if self._active_pid and self._paused:
                try:
                    parent = psutil.Process(self._active_pid)
                    parent.resume()
                    for child in parent.children(recursive=True):
                        try:
                            child.resume()
                        except Exception:
                            pass
                    self._paused = False
                    self.task_log.emit(self.spec.task_id, "[SYSTEM] Процесс возобновлен.")
                except Exception as exc:
                    self.task_log.emit(self.spec.task_id, f"[WARN] Ошибка возобновления: {exc}")

    @staticmethod
    def _terminate_pid_tree(pid: int):
        try:
            parent = psutil.Process(pid)
            for child in parent.children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
            parent.kill()
        except Exception:
            pass

    def kill_process_tree(self):
        with QMutexLocker(self._mutex):
            self._cancelled = True
            self._paused = False
            pid = self._active_pid
        if pid:
            self._terminate_pid_tree(pid)
            self.task_log.emit(self.spec.task_id, "[SYSTEM] Дерево процессов принудительно завершено.")

    def _run_post_callback(self, success: bool, log_text: str):
        if self.spec.post_callback:
            try:
                self.spec.post_callback(success, log_text)
            except Exception as cb_err:
                self.task_log.emit(self.spec.task_id, f"[WARN] Post-callback: {cb_err}")

    def run(self):
        full_cmd_str = self.get_formatted_command()
        self.task_started.emit(self.spec.task_id, full_cmd_str)

        if self.spec.native_callable:
            success = False
            final_msg = "Готово"
            try:
                self.task_log.emit(self.spec.task_id, f">>> Запуск встроенного модуля: {self.spec.title}")

                def report_cb(pct: float, msg: str):
                    if self._cancelled:
                        raise InterruptedError("Отменено пользователем")
                    self.task_progress.emit(self.spec.task_id, pct, msg)
                    self.task_log.emit(self.spec.task_id, f"[CORE] {pct:.1f}% — {msg}")

                if self._cancelled:
                    raise InterruptedError("Отменено пользователем")

                result_msg = self.spec.native_callable(report_cb)
                if self._cancelled:
                    raise InterruptedError("Отменено пользователем")
                success = True
                final_msg = result_msg or "Готово"
                self.task_progress.emit(self.spec.task_id, 100.0, "Завершено")
            except InterruptedError:
                final_msg = "Отменено пользователем"
                self.task_log.emit(self.spec.task_id, "[STOP] Отменено пользователем")
            except Exception as exc:
                final_msg = str(exc)
                self.task_log.emit(self.spec.task_id, f"[ERROR] {exc}")
            finally:
                self._run_post_callback(success, final_msg)
            self.task_finished.emit(self.spec.task_id, success, final_msg, self.spec.output_path)
            return

        parser = RegexStreamParser(initial_duration=self.spec.expected_duration_sec)
        total_steps = max(1, len(self.spec.commands))
        collected_output: List[str] = []

        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        child_env["PYTHONUTF8"] = "1"

        def _handle_line(line: str, step_idx: int):
            collected_output.append(line)
            if len(collected_output) > 300:
                collected_output.pop(0)
            self.task_log.emit(self.spec.task_id, line)
            parsed = parser.parse_line(line)
            if parsed:
                raw_pct, metrics = parsed
                overall_pct = ((step_idx + (raw_pct / 100.0)) / total_steps) * 100.0
                self.task_progress.emit(self.spec.task_id, overall_pct, metrics)

        success = False
        final_msg = "Успешно выполнено"
        try:
            for step_idx, cmd in enumerate(self.spec.commands):
                if self._cancelled:
                    final_msg = "Отменено пользователем"
                    return

                is_7z = bool(cmd) and os.path.basename(str(cmd[0])).lower().startswith("7z")
                step_str = " ".join([self._mask_arg(a, is_7z_cmd=is_7z) for a in cmd])
                self.task_log.emit(self.spec.task_id, f"\n>>> [Шаг {step_idx + 1}/{total_steps}] $ {step_str}")

                try:
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL,
                        cwd=self.spec.working_dir or None,
                        env=child_env,
                        bufsize=0,
                        creationflags=CREATE_NO_WINDOW,
                    )
                except FileNotFoundError:
                    final_msg = f"Бинарник '{cmd[0]}' не найден. Установите его в окне «CLI утилиты»."
                    self.task_log.emit(self.spec.task_id, f"[FATAL] {final_msg}")
                    return
                except Exception as exc:
                    final_msg = f"Ошибка запуска процесса: {exc}"
                    self.task_log.emit(self.spec.task_id, f"[FATAL] {final_msg}")
                    return

                with QMutexLocker(self._mutex):
                    self._active_pid = proc.pid
                    already_cancelled = self._cancelled

                if already_cancelled:
                    self._terminate_pid_tree(proc.pid)
                    try:
                        proc.wait(timeout=5)
                    except Exception:
                        pass
                    final_msg = "Отменено пользователем"
                    return

                try:
                    ps_proc = psutil.Process(proc.pid)
                    if sys.platform == "win32":
                        ps_proc.nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS)
                except Exception:
                    pass

                byte_buf = b""
                try:
                    while True:
                        if self._cancelled:
                            break
                        chunk = proc.stdout.read(4096) if proc.stdout else b""
                        if not chunk:
                            if byte_buf:
                                line = _decode_console_bytes(byte_buf).strip()
                                byte_buf = b""
                                if line:
                                    _handle_line(line, step_idx)
                            break
                        byte_buf += chunk
                        while True:
                            idx_r = byte_buf.find(b"\r")
                            idx_n = byte_buf.find(b"\n")
                            if idx_r == -1 and idx_n == -1:
                                break
                            pos = idx_n if idx_r == -1 else (idx_r if idx_n == -1 else min(idx_r, idx_n))
                            raw_line = byte_buf[:pos]
                            byte_buf = byte_buf[pos + 1:]
                            line = _decode_console_bytes(raw_line).strip()
                            if line:
                                _handle_line(line, step_idx)
                finally:
                    if proc.stdout:
                        try:
                            proc.stdout.close()
                        except Exception:
                            pass
                    try:
                        proc.wait(timeout=5 if self._cancelled else None)
                    except subprocess.TimeoutExpired:
                        self._terminate_pid_tree(proc.pid)
                        try:
                            proc.wait(timeout=3)
                        except Exception:
                            pass
                    with QMutexLocker(self._mutex):
                        self._active_pid = None
                        self._paused = False

                if self._cancelled:
                    final_msg = "Отменено пользователем"
                    return

                if proc.returncode != 0:
                    full_tail = "\n".join(collected_output[-15:]).lower()
                    if (
                        "unable to download video subtitles" in full_tail
                        and (
                            "merging formats into" in full_tail
                            or "has already been downloaded" in full_tail
                            or "[sponsorblock]" in full_tail
                        )
                    ):
                        self.task_log.emit(
                            self.spec.task_id,
                            "[INFO] Видео скачано (часть субтитров пропущена из-за лимита YouTube 429).",
                        )
                    else:
                        tail = "\n".join(collected_output[-4:])
                        final_msg = f"Код возврата {proc.returncode}: {tail}"
                        return

                step_done_pct = ((step_idx + 1) / total_steps) * 100.0
                self.task_progress.emit(self.spec.task_id, step_done_pct, f"Шаг {step_idx + 1}/{total_steps} готов")

            if self._cancelled:
                final_msg = "Отменено пользователем"
                return

            success = True
            self.task_progress.emit(self.spec.task_id, 100.0, "Завершено")
        finally:
            self._run_post_callback(success, "\n".join(collected_output))
            self.task_finished.emit(self.spec.task_id, success, final_msg, self.spec.output_path)


class BatchProcessEngine(QObject):
    task_added = Signal(TaskSpec)
    task_started = Signal(str, str)
    task_progress = Signal(str, float, str)
    task_log = Signal(str, str)
    task_finished = Signal(str, bool, str, str)
    active_count_changed = Signal(int)

    def __init__(self, max_concurrent: int = 2):
        super().__init__()
        self.max_concurrent = max_concurrent
        self.queue: List[TaskSpec] = []
        self.active_workers: Dict[str, AsyncTaskWorker] = {}

    def submit_task(self, spec: TaskSpec):
        self.queue.append(spec)
        self.task_added.emit(spec)
        self._pump_queue()

    def _pump_queue(self):
        while len(self.active_workers) < self.max_concurrent and self.queue:
            spec = self.queue.pop(0)
            worker = AsyncTaskWorker(spec, self)
            worker.task_started.connect(self.task_started.emit)
            worker.task_progress.connect(self.task_progress.emit)
            worker.task_log.connect(self.task_log.emit)
            worker.task_finished.connect(self._on_worker_finished)
            worker.finished.connect(worker.deleteLater)
            self.active_workers[spec.task_id] = worker
            worker.start()
        self.active_count_changed.emit(len(self.active_workers))

    def _on_worker_finished(self, task_id: str, success: bool, msg: str, out_path: str):
        self.active_workers.pop(task_id, None)
        self.task_finished.emit(task_id, success, msg, out_path)
        self._pump_queue()

    def pause_task(self, task_id: str):
        if task_id in self.active_workers:
            self.active_workers[task_id].pause_process()

    def resume_task(self, task_id: str):
        if task_id in self.active_workers:
            self.active_workers[task_id].resume_process()

    def cancel_task(self, task_id: str):
        for i, sp in enumerate(self.queue):
            if sp.task_id == task_id:
                self.queue.pop(i)
                if sp.post_callback:
                    try:
                        sp.post_callback(False, "Удалено из очереди")
                    except Exception:
                        pass
                self.task_finished.emit(task_id, False, "Удалено из очереди", sp.output_path)
                return
        if task_id in self.active_workers:
            self.active_workers[task_id].kill_process_tree()
