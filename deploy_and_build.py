# -*- coding: utf-8 -*-
"""
deploy_and_build.py — Сборщик нативного CyberObsidianCore.exe (v6.0).
Подготавливает ./bin (включая 7z.dll и ./bin/models), генерирует строгую иконку
в стиле Architectural Obsidian и собирает .EXE через PyInstaller.
По умолчанию собирает БЕЗ --uac-admin, чтобы в Windows работал Drag-and-Drop из Проводника;
передайте флаг --uac-admin при необходимости принудительного запуска от Администратора.
"""

import os
import sys
import shutil
import subprocess

from core_engine import APP_VERSION

REQUIRED_PACKAGES = [
    "PySide6",
    "psutil",
    "pillow",
    "pymupdf",
    "python-docx",
    "pyinstaller",
]


def install_dependencies():
    print("=== [1/5] Проверка и установка зависимостей Python ===")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade"] + REQUIRED_PACKAGES)


def populate_portable_bin(base_dir: str):
    print("=== [2/5] Подготовка портативной директории ./bin ===")
    from core_engine import resolve_tool, copy_tool_with_companions, heal_realesrgan_models

    bin_dir = os.path.join(base_dir, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    heal_realesrgan_models(bin_dir)

    portable_keys = ["ffmpeg", "ffprobe", "yt-dlp", "aria2c", "pandoc", "7z"]
    for key in portable_keys:
        found = resolve_tool(key)
        if found and os.path.isfile(found):
            try:
                copy_tool_with_companions(found, bin_dir)
                print(f"  [+] Утилита {key} подготовлена в ./bin")
            except Exception as exc:
                print(f"  [!] Не удалось скопировать {key}: {exc}")


def generate_cyber_icon(ico_path: str):
    print("=== [3/5] Генерация иконки cyber_obsidian.ico (Architectural Obsidian) ===")
    from PIL import Image, ImageDraw

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Графитовая подложка с тонкой рамкой
    draw.rounded_rectangle([14, 14, size - 14, size - 14], radius=48, fill=(14, 17, 23, 255), outline=(30, 36, 48, 255), width=5)

    # Граненый обсидиановый кристалл (графит + индиго)
    top = (size // 2, 42)
    ul = (62, 102)
    ur = (size - 62, 102)
    bot = (size // 2, size - 42)
    core = (size // 2, 118)

    draw.polygon([top, ul, core], fill=(42, 49, 66, 255))
    draw.polygon([top, core, ur], fill=(59, 69, 96, 255))
    draw.polygon([ul, core, bot], fill=(21, 26, 36, 255))
    draw.polygon([core, ur, bot], fill=(79, 91, 213, 255))

    draw.line([ul, core, ur], fill=(234, 238, 246, 55), width=2)
    draw.line([core, bot], fill=(234, 238, 246, 55), width=2)
    draw.polygon([top, ur, bot, ul], outline=(138, 148, 166, 175), width=4)

    img.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])


def compile_executable(ico_path: str, uac_admin: bool = False) -> str:
    mode_lbl = "с --uac-admin" if uac_admin else "без UAC (работает Drag-and-Drop)"
    print(f"=== [4/5] Компиляция CyberObsidianCore.exe ({mode_lbl}) ===")
    base_dir = os.path.dirname(os.path.abspath(__file__))
    main_script = os.path.join(base_dir, "main.py")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "CyberObsidianCore",
        "--icon", ico_path,
    ]
    if uac_admin:
        cmd.append("--uac-admin")
    cmd.append(main_script)

    subprocess.check_call(cmd, cwd=base_dir)

    dist_exe = os.path.join(base_dir, "dist", "CyberObsidianCore.exe")
    final_exe = os.path.join(base_dir, "CyberObsidianCore.exe")
    if os.path.isfile(dist_exe):
        shutil.copy2(dist_exe, final_exe)
    print(f"[OK] Исполняемый файл готов: {final_exe}")
    return final_exe


def create_desktop_shortcut(exe_path: str, ico_path: str):
    print("=== [5/5] Обновление ярлыка на Рабочем столе Windows ===")
    if sys.platform != "win32":
        return
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    lnk_path = os.path.join(desktop, "CyberObsidian Core.lnk")
    work_dir = os.path.dirname(exe_path)

    ps_script = (
        f'$ws = New-Object -ComObject WScript.Shell; '
        f'$s = $ws.CreateShortcut("{lnk_path}"); '
        f'$s.TargetPath = "{exe_path}"; '
        f'$s.WorkingDirectory = "{work_dir}"; '
        f'$s.IconLocation = "{ico_path}"; '
        f'$s.Description = "CyberObsidian Core v{APP_VERSION}"; '
        f'$s.Save()'
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=False)


if __name__ == "__main__":
    base = os.path.dirname(os.path.abspath(__file__))
    ico_file = os.path.join(base, "cyber_obsidian.ico")
    want_admin = "--uac-admin" in sys.argv

    install_dependencies()
    populate_portable_bin(base)
    generate_cyber_icon(ico_file)
    built_exe = compile_executable(ico_file, uac_admin=want_admin)
    create_desktop_shortcut(built_exe, ico_file)
    print(f"\nCyberObsidian Core v{APP_VERSION} собран.")
