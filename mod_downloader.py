# -*- coding: utf-8 -*-
"""
mod_downloader.py — Модуль 2: Загрузчик медиа (yt-dlp + Aria2c + SponsorBlock).
Асинхронное извлечение cookies с гарантированным перезапуском браузера,
изолированные временные копии cookies на задачу и отменяемый опрос потоков.
"""

import os
import json
import time
import uuid
import shutil
import threading
import webbrowser
import urllib.request
import subprocess
from typing import Dict, Any, List, Optional, Tuple

import psutil
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QComboBox, QCheckBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QFileDialog, QMessageBox,
    QDialog, QPlainTextEdit, QApplication, QAbstractItemView
)

from core_engine import (
    BatchProcessEngine, TaskSpec, OutputDirectoryManager,
    resolve_tool, get_bin_dir, CREATE_NO_WINDOW
)
from ui_cyber_widgets import (
    CYBER_OBSIDIAN_QSS, HoloCard, COLOR_ACCENT, COLOR_CYAN, COLOR_EMERALD,
    COLOR_AMBER, COLOR_TEXT_MAIN, COLOR_TEXT_DIM, COLOR_INPUT, COLOR_BORDER
)

# (display_name, ytdlp_browser_key, raw_profile_dir, exe_name, exe_path_substr)
BROWSER_PROFILES: List[Tuple[str, str, str, str, str]] = [
    ("Не использовать (публичный доступ)", "none", "", "", ""),
    ("Файл cookies.txt (обход v20 и 18+)", "file", "", "", ""),
    ("Mozilla Firefox", "firefox", "", "firefox.exe", "firefox"),
    ("Google Chrome", "chrome", r"%LOCALAPPDATA%\Google\Chrome\User Data", "chrome.exe", "chrome"),
    ("Microsoft Edge", "edge", r"%LOCALAPPDATA%\Microsoft\Edge\User Data", "msedge.exe", "edge"),
    ("Opera GX", "opera", r"%APPDATA%\Opera Software\Opera GX Stable", "opera.exe", "opera"),
    ("Opera", "opera", r"%APPDATA%\Opera Software\Opera Stable", "opera.exe", "opera"),
    ("Яндекс Браузер", "chrome", r"%LOCALAPPDATA%\Yandex\YandexBrowser\User Data", "browser.exe", "yandex"),
    ("Brave", "brave", r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data", "brave.exe", "brave"),
    ("Vivaldi", "vivaldi", r"%LOCALAPPDATA%\Vivaldi\User Data", "vivaldi.exe", "vivaldi"),
]

YOUTUBE_STRICT_AUTH_NAMES = {
    "SID", "HSID", "SSID", "APISID", "SAPISID",
    "LOGIN_INFO", "__Secure-1PSID", "__Secure-3PSID", "__Secure-1PAPISID", "__Secure-3PAPISID"
}


def get_universal_cached_cookies_path() -> str:
    return os.path.join(get_bin_dir(), "obsidian_cookies.txt")


def get_runtime_cookie_copy_path(source_cookie_file: str, tag: str = "") -> str:
    suffix = f"_{tag}" if tag else ""
    runtime_copy = os.path.join(get_bin_dir(), f"obsidian_cookies_runtime{suffix}.txt")
    try:
        if os.path.abspath(source_cookie_file) != os.path.abspath(runtime_copy):
            shutil.copy2(source_cookie_file, runtime_copy)
            return runtime_copy
    except OSError:
        pass
    return source_cookie_file


def verify_cookie_file_authenticity(file_path: str) -> Tuple[bool, int, int, bool]:
    if not file_path or not os.path.isfile(file_path):
        return False, 0, 0, False

    total_cookies = 0
    yt_auth_count = 0
    google_auth_count = 0
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split("\t")
                if len(parts) >= 7:
                    total_cookies += 1
                    domain, cookie_name = parts[0].lower(), parts[5]
                    if "youtube.com" in domain and cookie_name in YOUTUBE_STRICT_AUTH_NAMES:
                        yt_auth_count += 1
                    elif "google.com" in domain and cookie_name in YOUTUBE_STRICT_AUTH_NAMES:
                        google_auth_count += 1
    except OSError:
        return False, 0, 0, False

    only_google = (yt_auth_count == 0 and google_auth_count > 0)
    return (yt_auth_count >= 3), total_cookies, yt_auth_count, only_google


def _matches_browser_proc(proc_info: dict, exe_name: str, path_hint: str = "") -> bool:
    name = (proc_info.get("name") or "").lower()
    if name != exe_name.lower():
        return False
    if path_hint:
        exe_path = (proc_info.get("exe") or "").lower()
        if exe_path and path_hint.lower() not in exe_path:
            return False
    return True


def find_running_browser_exe(exe_name: str, path_hint: str = "") -> Optional[str]:
    if not exe_name:
        return None
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if _matches_browser_proc(proc.info, exe_name, path_hint):
                return proc.info.get("exe")
        except Exception:
            pass
    return None


def gracefully_close_browser(exe_name: str, path_hint: str = ""):
    if not exe_name:
        return
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if _matches_browser_proc(proc.info, exe_name, path_hint):
                proc.terminate()
        except Exception:
            pass

    for _ in range(15):
        if not find_running_browser_exe(exe_name, path_hint):
            break
        time.sleep(0.2)

    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if _matches_browser_proc(proc.info, exe_name, path_hint):
                proc.kill()
        except Exception:
            pass
    time.sleep(0.3)


def build_cookie_cli_args(
    browser_idx: int,
    cookie_txt_path: str = "",
    runtime_tag: str = "",
    created_files: Optional[List[str]] = None,
) -> List[str]:
    if browser_idx <= 0 or browser_idx >= len(BROWSER_PROFILES):
        return []

    _, ytdlp_key, raw_profile_dir, _, _ = BROWSER_PROFILES[browser_idx]

    if ytdlp_key == "file":
        if cookie_txt_path and os.path.isfile(cookie_txt_path):
            rt = get_runtime_cookie_copy_path(cookie_txt_path, tag=runtime_tag)
            if created_files is not None and rt != cookie_txt_path:
                created_files.append(rt)
            return ["--cookies", rt]
        return []

    if cookie_txt_path and os.path.isfile(cookie_txt_path):
        is_valid, _, _, _ = verify_cookie_file_authenticity(cookie_txt_path)
        if is_valid:
            rt = get_runtime_cookie_copy_path(cookie_txt_path, tag=runtime_tag)
            if created_files is not None and rt != cookie_txt_path:
                created_files.append(rt)
            return ["--cookies", rt]

    if raw_profile_dir:
        expanded = os.path.expandvars(raw_profile_dir)
        if os.path.isdir(expanded):
            return ["--cookies-from-browser", f"{ytdlp_key}:{expanded}"]
    return ["--cookies-from-browser", ytdlp_key]


class _CookieExtractWorker(QThread):
    log_line = Signal(str)
    extract_done = Signal(bool, int, int, str, str)

    def __init__(
        self,
        ytdlp: str,
        b_title: str,
        ytdlp_key: str,
        profile_dir: str,
        exe_name: str,
        path_hint: str,
        running_exe: Optional[str],
        relaunch_after: bool,
        test_url: str,
        parent=None,
    ):
        super().__init__(parent)
        self.ytdlp = ytdlp
        self.b_title = b_title
        self.ytdlp_key = ytdlp_key
        self.profile_dir = profile_dir
        self.exe_name = exe_name
        self.path_hint = path_hint
        self.running_exe = running_exe
        self.relaunch_after = relaunch_after
        self.test_url = test_url

    def run(self):
        cache_p = get_universal_cached_cookies_path()
        out_log = ""
        try:
            if self.relaunch_after and self.exe_name:
                self.log_line.emit(f"Закрытие {self.b_title} для чтения базы cookies...")
                gracefully_close_browser(self.exe_name, self.path_hint)

            with open(cache_p, "w", encoding="utf-8") as f:
                f.write("# Netscape HTTP Cookie File\n\n")

            browser_arg = f"{self.ytdlp_key}:{self.profile_dir}" if self.profile_dir else self.ytdlp_key
            cmd = [
                self.ytdlp,
                "--encoding", "utf-8",
                "--cookies-from-browser", browser_arg,
                "--cookies", cache_p,
                "--simulate",
                "--no-warnings",
                self.test_url,
            ]
            self.log_line.emit(f">>> Извлечение из {self.b_title}\n$ {' '.join(cmd)}")
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=25,
            )
            out_log = (proc.stdout + "\n" + proc.stderr).strip()
        except Exception as exc:
            out_log = str(exc)
        finally:
            if self.relaunch_after and self.running_exe and os.path.isfile(self.running_exe):
                try:
                    subprocess.Popen([self.running_exe], creationflags=CREATE_NO_WINDOW)
                except Exception:
                    pass

        is_valid, total_c, yt_auth_c, _ = verify_cookie_file_authenticity(cache_p)
        if not is_valid and os.path.isfile(cache_p):
            try:
                os.remove(cache_p)
            except OSError:
                pass
        self.extract_done.emit(is_valid, total_c, yt_auth_c, cache_p, out_log)


class CookieAssistantDialog(QDialog):
    """Мастер импорта и проверки cookies для YouTube (.youtube.com)."""
    cookies_ready = Signal(str)

    def __init__(self, selected_browser_idx: int, test_url: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowTitle("Авторизация и настройка Cookies")
        self.resize(760, 520)
        self.setStyleSheet(CYBER_OBSIDIAN_QSS)
        self.selected_browser_idx = max(2, selected_browser_idx) if selected_browser_idx != 1 else 5
        self.test_url = test_url.strip() or "https://www.youtube.com/watch?v=jNQXAC9IVRw"
        self._extract_worker: Optional[_CookieExtractWorker] = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        lbl_t = QLabel("Импорт и проверка сессии YouTube (.youtube.com)")
        lbl_t.setObjectName("SectionTitle")
        lay.addWidget(lbl_t)

        card2 = HoloCard(accent_hex=COLOR_EMERALD)
        c2_lay = QVBoxLayout(card2)
        c2_lay.setContentsMargins(12, 10, 12, 10)
        c2_lay.setSpacing(8)
        lbl_2 = QLabel("Способ 1. Импорт из буфера обмена (подходит для Chrome, Edge, Opera, Яндекс)")
        lbl_2.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; font-weight: 600;")
        c2_lay.addWidget(lbl_2)

        lbl_info = QLabel(
            "Нажимайте «Copy» в расширении «Get cookies.txt LOCALLY» именно на открытой вкладке youtube.com:\n"
            "1. Откройте youtube.com в браузере и убедитесь, что выполнен вход в аккаунт.\n"
            "2. Откройте расширение «Get cookies.txt LOCALLY» и нажмите «Copy».\n"
            "3. Нажмите «Вставить из буфера» ниже."
        )
        lbl_info.setObjectName("SubLabel")
        lbl_info.setWordWrap(True)
        c2_lay.addWidget(lbl_info)

        row_ext = QHBoxLayout()
        btn_open_yt = QPushButton("Открыть YouTube")
        btn_open_yt.clicked.connect(lambda: webbrowser.open("https://www.youtube.com"))

        btn_open_ext = QPushButton("Расширение Get cookies.txt")
        btn_open_ext.clicked.connect(
            lambda: webbrowser.open("https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc")
        )

        btn_paste_clip = QPushButton("Вставить cookies из буфера")
        btn_paste_clip.setObjectName("EmeraldActionBtn")
        btn_paste_clip.setMinimumHeight(34)
        btn_paste_clip.clicked.connect(self._import_from_clipboard)

        row_ext.addWidget(btn_open_yt)
        row_ext.addWidget(btn_open_ext)
        row_ext.addWidget(btn_paste_clip, 1)
        c2_lay.addLayout(row_ext)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setPlaceholderText("Журнал проверки cookies (либо вставьте сюда содержимое cookies.txt)...")
        c2_lay.addWidget(self.txt_log, 1)
        lay.addWidget(card2, 1)

        card1 = HoloCard(accent_hex=COLOR_CYAN)
        c1_lay = QVBoxLayout(card1)
        c1_lay.setContentsMargins(12, 10, 12, 10)
        c1_lay.setSpacing(8)
        lbl_1 = QLabel("Способ 2. Прямое чтение профиля браузера (оптимально для Firefox)")
        lbl_1.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; font-weight: 600;")
        c1_lay.addWidget(lbl_1)

        row_b = QHBoxLayout()
        row_b.addWidget(QLabel("Браузер:"))
        self.cmb_b = QComboBox()
        for idx in range(2, len(BROWSER_PROFILES)):
            self.cmb_b.addItem(BROWSER_PROFILES[idx][0], idx)
        for i in range(self.cmb_b.count()):
            if self.cmb_b.itemData(i) == self.selected_browser_idx:
                self.cmb_b.setCurrentIndex(i)
                break
        row_b.addWidget(self.cmb_b, 1)

        self.btn_try_direct = QPushButton("Извлечь напрямую")
        self.btn_try_direct.clicked.connect(self._try_direct_browser_extraction)
        row_b.addWidget(self.btn_try_direct)
        c1_lay.addLayout(row_b)
        lay.addWidget(card1)

        bot = QHBoxLayout()
        self.lbl_status = QLabel("")
        bot.addWidget(self.lbl_status, 1)
        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.reject)
        bot.addWidget(btn_close)
        lay.addLayout(bot)

        self._check_existing_cache()

    def _check_existing_cache(self):
        cache_p = get_universal_cached_cookies_path()
        ok, total, yt_cnt, only_google = verify_cookie_file_authenticity(cache_p)
        if ok:
            self.lbl_status.setText(f"Кэш активен: {total} записей ({yt_cnt} токенов .youtube.com)")
            self.lbl_status.setStyleSheet(f"color: {COLOR_EMERALD}; font-weight: 600;")
        elif only_google:
            self.lbl_status.setText("Обнаружены только cookies google.com без домена .youtube.com.")
            self.lbl_status.setStyleSheet(f"color: {COLOR_AMBER}; font-weight: 600;")
        else:
            if os.path.isfile(cache_p):
                try:
                    os.remove(cache_p)
                except OSError:
                    pass
            self.lbl_status.setText("Кэш cookies для .youtube.com не загружен.")
            self.lbl_status.setStyleSheet(f"color: {COLOR_TEXT_DIM}; font-weight: 500;")

    def _import_from_clipboard(self):
        clip_text = QApplication.clipboard().text().strip()
        box_text = self.txt_log.toPlainText().strip()
        raw_text = clip_text if ("\t" in clip_text) else box_text

        if not raw_text or ("\t" not in raw_text):
            QMessageBox.warning(
                self,
                "Нет данных cookies",
                "В буфере обмена нет строк в формате Netscape cookies.txt.\n\n"
                "Откройте youtube.com, нажмите Copy в расширении «Get cookies.txt LOCALLY» и повторите попытку."
            )
            return

        cache_p = get_universal_cached_cookies_path()
        try:
            with open(cache_p, "w", encoding="utf-8") as f:
                if not raw_text.startswith("# Netscape HTTP Cookie File"):
                    f.write("# Netscape HTTP Cookie File\n")
                f.write(raw_text + "\n")
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка записи", str(exc))
            return

        is_valid, total_c, yt_auth_c, only_google = verify_cookie_file_authenticity(cache_p)

        if only_google:
            QMessageBox.warning(
                self,
                "Неверный домен",
                "Скопированы cookies домена google.com вместо youtube.com.\n"
                "Перейдите на вкладку youtube.com и скопируйте cookies оттуда."
            )
            self._check_existing_cache()
            return

        if not is_valid:
            QMessageBox.warning(
                self,
                "Нет авторизации YouTube",
                f"Из {total_c} записей найдено только {yt_auth_c} токенов авторизации .youtube.com.\n"
                "Убедитесь, что выполнен вход в аккаунт на youtube.com."
            )
            self._check_existing_cache()
            return

        self._check_existing_cache()
        self.cookies_ready.emit(cache_p)
        QMessageBox.information(
            self,
            "Cookies сохранены",
            f"Файл сохранен: {cache_p}\n"
            f"Всего записей: {total_c} · Токенов .youtube.com: {yt_auth_c}"
        )
        self.accept()

    def _try_direct_browser_extraction(self):
        if self._extract_worker and self._extract_worker.isRunning():
            return
        b_idx = self.cmb_b.currentData()
        b_title, ytdlp_key, raw_dir, exe_name, path_hint = BROWSER_PROFILES[b_idx]
        ytdlp = resolve_tool("yt-dlp")
        if not ytdlp:
            QMessageBox.warning(self, "yt-dlp не найден", "Установите yt-dlp в окне «CLI утилиты».")
            return

        profile_dir = os.path.expandvars(raw_dir) if raw_dir else ""
        if raw_dir and not os.path.isdir(profile_dir):
            self.txt_log.appendPlainText(f"[ERROR] Профиль {b_title} не найден: {profile_dir}")
            return

        running_exe = find_running_browser_exe(exe_name, path_hint)
        relaunch_after = False
        if running_exe and ytdlp_key != "firefox":
            ans = QMessageBox.question(
                self,
                f"Закрытие {b_title}",
                f"Для чтения базы cookies нужно временно закрыть {b_title} (после чтения он запустится обратно).\n"
                "Продолжить?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if ans != QMessageBox.Yes:
                return
            relaunch_after = True

        self.btn_try_direct.setEnabled(False)
        self._extract_worker = _CookieExtractWorker(
            ytdlp=ytdlp,
            b_title=b_title,
            ytdlp_key=ytdlp_key,
            profile_dir=profile_dir,
            exe_name=exe_name,
            path_hint=path_hint,
            running_exe=running_exe,
            relaunch_after=relaunch_after,
            test_url=self.test_url,
            parent=self,
        )
        self._extract_worker.log_line.connect(self.txt_log.appendPlainText)
        self._extract_worker.extract_done.connect(lambda ok, tot, yt, cp, log: self._on_extract_done(b_title, ok, tot, yt, cp, log))
        self._extract_worker.finished.connect(self._extract_worker.deleteLater)
        self._extract_worker.start()

    def _on_extract_done(self, b_title: str, is_valid: bool, total_c: int, yt_auth_c: int, cache_p: str, out_log: str):
        self._extract_worker = None
        self.btn_try_direct.setEnabled(True)
        if is_valid:
            self._check_existing_cache()
            self.cookies_ready.emit(cache_p)
            QMessageBox.information(
                self,
                "Cookies извлечены",
                f"Из профиля {b_title} получено {total_c} записей ({yt_auth_c} токенов .youtube.com)."
            )
            self.accept()
        else:
            self.txt_log.appendPlainText(
                f"\n[ОТЧЕТ] Найдено токенов .youtube.com: {yt_auth_c}\n{out_log[:320]}\n"
                "Используйте импорт из буфера обмена (Способ 1)."
            )
            self._check_existing_cache()

    def done(self, result: int):
        if self._extract_worker and self._extract_worker.isRunning():
            self._extract_worker.wait(5000)
        super().done(result)


class UrlProbeWorker(QThread):
    """Асинхронный отменяемый опрос `yt-dlp -J` и загрузка превью."""
    probe_done = Signal(dict, bytes, str)

    def __init__(self, url: str, browser_idx: int = 0, cookie_txt_path: str = "", parent=None):
        super().__init__(parent)
        self.url = url
        self.browser_idx = browser_idx
        self.cookie_txt_path = cookie_txt_path
        self._abort = False
        self._proc_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

    def cancel(self):
        self._abort = True
        with self._proc_lock:
            proc = self._proc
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

    def run(self):
        ytdlp = resolve_tool("yt-dlp")
        if not ytdlp:
            self.probe_done.emit({}, b"", "Утилита yt-dlp не найдена. Установите её в окне «CLI утилиты».")
            return

        temp_files: List[str] = []
        tag = f"probe_{str(uuid.uuid4())[:6]}"
        cmd = [ytdlp, "--encoding", "utf-8", "-J", "--no-playlist", "--no-warnings"]
        cmd += build_cookie_cli_args(self.browser_idx, self.cookie_txt_path, runtime_tag=tag, created_files=temp_files)
        cmd.append(self.url)

        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            with self._proc_lock:
                self._proc = proc
                already_aborted = self._abort
            if already_aborted:
                self.cancel()

            try:
                stdout_data, stderr_data = proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                self.cancel()
                proc.communicate()
                self.probe_done.emit({}, b"", "Превышено время ожидания ответа yt-dlp (30 с).")
                return
            finally:
                with self._proc_lock:
                    if self._proc is proc:
                        self._proc = None

            if self._abort:
                return

            if proc.returncode != 0:
                raw_err = (stderr_data or stdout_data).strip()
                if "sign in to confirm your age" in raw_err.lower():
                    raw_err = (
                        "Видео с ограничением 18+: требуются cookies домена .youtube.com. "
                        "Настройте их через кнопку «Настроить Cookies»."
                    )
                self.probe_done.emit({}, b"", raw_err)
                return

            info = json.loads(stdout_data or "{}")
            thumb_bytes = b""
            thumb_url = info.get("thumbnail", "")
            if thumb_url and not self._abort:
                try:
                    req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        thumb_bytes = resp.read()
                except Exception:
                    pass

            if not self._abort:
                self.probe_done.emit(info, thumb_bytes, "")
        except Exception as exc:
            if not self._abort:
                self.probe_done.emit({}, b"", str(exc))
        finally:
            for f in temp_files:
                if os.path.isfile(f):
                    try:
                        os.remove(f)
                    except OSError:
                        pass


class UltimateDownloaderModule(QWidget):
    """Модуль загрузки потокового медиа (yt-dlp + Aria2c + SponsorBlock)."""

    def __init__(self, engine: BatchProcessEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.probe_worker: Optional[UrlProbeWorker] = None
        self.current_duration: float = 0.0
        self.download_dir = os.path.normpath(os.path.join(os.path.expanduser("~"), "Downloads"))
        self._build_ui()

    def shutdown_workers(self):
        if self.probe_worker and self.probe_worker.isRunning():
            self.probe_worker.cancel()
            self.probe_worker.wait(3000)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(8)

        top_card = HoloCard(accent_hex=COLOR_CYAN)
        top_lay = QHBoxLayout(top_card)
        top_lay.setContentsMargins(12, 10, 12, 10)
        top_lay.setSpacing(12)

        self.lbl_thumb = QLabel("Нет превью")
        self.lbl_thumb.setFixedSize(200, 112)
        self.lbl_thumb.setAlignment(Qt.AlignCenter)
        self.lbl_thumb.setStyleSheet(
            f"background-color: {COLOR_INPUT}; border: 1px solid {COLOR_BORDER}; "
            f"border-radius: 6px; color: {COLOR_TEXT_DIM}; font-size: 12px;"
        )
        top_lay.addWidget(self.lbl_thumb)

        url_col = QVBoxLayout()
        url_col.setSpacing(6)
        url_row = QHBoxLayout()
        self.ed_url = QLineEdit()
        self.ed_url.setPlaceholderText("URL видео или плейлиста (YouTube, Twitch, Vimeo, VK, TikTok...)")
        self.btn_analyze = QPushButton("Анализировать (-J)")
        self.btn_analyze.setObjectName("CyanActionBtn")
        self.btn_analyze.clicked.connect(self.analyze_current_url)
        url_row.addWidget(self.ed_url, 1)
        url_row.addWidget(self.btn_analyze)
        url_col.addLayout(url_row)

        self.lbl_title = QLabel("Вставьте ссылку и нажмите «Анализировать»")
        self.lbl_title.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; font-weight: 600; font-size: 13px;")
        self.lbl_title.setWordWrap(True)
        url_col.addWidget(self.lbl_title)

        self.lbl_meta = QLabel("Канал: —  ·  Длительность: —  ·  Просмотров: —")
        self.lbl_meta.setObjectName("SubLabel")
        url_col.addWidget(self.lbl_meta)

        dir_row = QHBoxLayout()
        dir_row.addWidget(QLabel("Папка загрузки:"))
        self.ed_save_dir = QLineEdit(self.download_dir)
        btn_dir = QPushButton("Выбрать…")
        btn_dir.clicked.connect(self._browse_save_dir)
        dir_row.addWidget(self.ed_save_dir, 1)
        dir_row.addWidget(btn_dir)
        url_col.addLayout(dir_row)

        top_lay.addLayout(url_col, 1)
        root.addWidget(top_card)

        mid_row = QHBoxLayout()
        mid_row.setSpacing(8)

        fmt_card = HoloCard(accent_hex=COLOR_CYAN)
        fmt_lay = QVBoxLayout(fmt_card)
        fmt_lay.setContentsMargins(12, 10, 12, 10)
        fmt_lay.setSpacing(6)
        lbl_t = QLabel("Доступные форматы и потоки")
        lbl_t.setObjectName("SectionTitle")
        fmt_lay.addWidget(lbl_t)

        self.tbl_formats = QTableWidget(0, 7)
        self.tbl_formats.setHorizontalHeaderLabels([
            "ID", "Формат", "Качество", "FPS", "Видео", "Аудио", "Размер"
        ])
        self.tbl_formats.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_formats.verticalHeader().setVisible(False)
        self.tbl_formats.setWordWrap(False)
        fmt_hdr = self.tbl_formats.horizontalHeader()
        for col_idx in (0, 1, 3, 6):
            fmt_hdr.setSectionResizeMode(col_idx, QHeaderView.ResizeToContents)
        for col_idx in (2, 4, 5):
            fmt_hdr.setSectionResizeMode(col_idx, QHeaderView.Stretch)
        self.tbl_formats.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_formats.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tbl_formats.setAlternatingRowColors(True)
        fmt_lay.addWidget(self.tbl_formats, 1)
        mid_row.addWidget(fmt_card, 3)

        opt_card = HoloCard(accent_hex=COLOR_CYAN)
        opt_lay = QVBoxLayout(opt_card)
        opt_lay.setContentsMargins(12, 10, 12, 10)
        opt_lay.setSpacing(8)
        lbl_o = QLabel("Параметры загрузки и авторизация")
        lbl_o.setObjectName("SectionTitle")
        opt_lay.addWidget(lbl_o)

        grid = QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(QLabel("Профиль качества:"), 0, 0)
        self.cmb_preset = QComboBox()
        self.cmb_preset.addItems([
            "1080p MP4 (H.264 + AAC, совместимый)",
            "720p MP4 (H.264 + AAC)",
            "Максимальное качество (до 4K/8K, AV1/VP9)",
            "Только аудио (MP3 320k)",
            "Выбранный Format ID из таблицы",
        ])
        grid.addWidget(self.cmb_preset, 0, 1, 1, 2)

        self.chk_aria2c = QCheckBox("Многопоточная загрузка Aria2c (-x 16 -s 16)")
        self.chk_aria2c.setChecked(True)
        grid.addWidget(self.chk_aria2c, 1, 0, 1, 3)

        grid.addWidget(QLabel("Фрагмент (таймкод):"), 2, 0)
        self.ed_section = QLineEdit()
        self.ed_section.setPlaceholderText("напр. 00:01:15-00:03:40")
        grid.addWidget(self.ed_section, 2, 1, 1, 2)

        grid.addWidget(QLabel("Cookies / авторизация:"), 3, 0)
        self.cmb_cookies = QComboBox()
        for title, _, _, _, _ in BROWSER_PROFILES:
            self.cmb_cookies.addItem(title)
        self.cmb_cookies.currentIndexChanged.connect(self._on_cookie_mode_changed)
        grid.addWidget(self.cmb_cookies, 3, 1)

        self.btn_cookie_wizard = QPushButton("Настроить Cookies")
        self.btn_cookie_wizard.setObjectName("PurpleActionBtn")
        self.btn_cookie_wizard.clicked.connect(self._open_cookie_wizard)
        grid.addWidget(self.btn_cookie_wizard, 3, 2)

        grid.addWidget(QLabel("Файл cookies.txt:"), 4, 0)
        self.ed_cookies_txt = QLineEdit()
        self.ed_cookies_txt.setPlaceholderText("Путь к cookies.txt...")
        self.btn_browse_cookies = QPushButton("Обзор…")
        self.btn_browse_cookies.clicked.connect(self._browse_cookies_txt)
        grid.addWidget(self.ed_cookies_txt, 4, 1)
        grid.addWidget(self.btn_browse_cookies, 4, 2)

        self.chk_playlist = QCheckBox("Загружать весь плейлист / канал с нумерацией")
        grid.addWidget(self.chk_playlist, 5, 0, 1, 3)

        self.chk_subs = QCheckBox("Субтитры:")
        grid.addWidget(self.chk_subs, 6, 0)
        self.cmb_sub_langs = QComboBox()
        self.cmb_sub_langs.addItems([
            "Русские (ru)",
            "Английские (en)",
            "Русские и английские (ru,en)",
        ])
        grid.addWidget(self.cmb_sub_langs, 6, 1, 1, 2)

        opt_lay.addLayout(grid)

        lbl_sb = QLabel("SponsorBlock — вырезать сегменты:")
        lbl_sb.setStyleSheet(f"color: {COLOR_TEXT_DIM}; font-weight: 600; font-size: 12px; margin-top: 4px;")
        opt_lay.addWidget(lbl_sb)

        sb_grid = QGridLayout()
        sb_grid.setSpacing(6)
        self.chk_sb_sponsor = QCheckBox("Реклама (sponsor)")
        self.chk_sb_intro = QCheckBox("Интро (intro)")
        self.chk_sb_outro = QCheckBox("Аутро (outro)")
        self.chk_sb_selfpromo = QCheckBox("Самореклама (selfpromo)")
        sb_grid.addWidget(self.chk_sb_sponsor, 0, 0)
        sb_grid.addWidget(self.chk_sb_intro, 0, 1)
        sb_grid.addWidget(self.chk_sb_outro, 1, 0)
        sb_grid.addWidget(self.chk_sb_selfpromo, 1, 1)
        opt_lay.addLayout(sb_grid)

        opt_lay.addStretch(1)

        btn_dl = QPushButton("Добавить загрузку в очередь")
        btn_dl.setObjectName("CyanActionBtn")
        btn_dl.setMinimumHeight(40)
        btn_dl.clicked.connect(self._enqueue_download)
        opt_lay.addWidget(btn_dl)

        mid_row.addWidget(opt_card, 2)
        root.addLayout(mid_row, 1)

        cached_p = get_universal_cached_cookies_path()
        is_ok, _, _, _ = verify_cookie_file_authenticity(cached_p)
        if is_ok:
            self.ed_cookies_txt.setText(cached_p)
            self.cmb_cookies.setCurrentIndex(1)
        else:
            self._on_cookie_mode_changed()

    def _on_cookie_mode_changed(self):
        idx = self.cmb_cookies.currentIndex()
        is_file_mode = (idx == 1)
        self.ed_cookies_txt.setEnabled(is_file_mode)
        self.btn_browse_cookies.setEnabled(is_file_mode)

    def _open_cookie_wizard(self):
        dlg = CookieAssistantDialog(
            selected_browser_idx=self.cmb_cookies.currentIndex(),
            test_url=self.ed_url.text(),
            parent=self,
        )
        dlg.cookies_ready.connect(self._on_cookies_ready)
        dlg.exec()

    def _on_cookies_ready(self, verified_path: str):
        self.ed_cookies_txt.setText(verified_path)
        self.cmb_cookies.setCurrentIndex(1)

    def _browse_cookies_txt(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Выбор cookies.txt (формат Netscape)", "", "Cookies (*.txt);;All (*.*)"
        )
        if p:
            _, total_c, _, only_google = verify_cookie_file_authenticity(p)
            if only_google:
                QMessageBox.warning(
                    self, "Неверный домен",
                    "В файле только cookies google.com без домена .youtube.com.\n"
                    "Экспортируйте cookies со страницы youtube.com."
                )
                return
            if total_c == 0:
                QMessageBox.warning(self, "Пустой файл", "В выбранном файле нет корректных записей cookies.")
                return
            self.ed_cookies_txt.setText(os.path.normpath(p))
            self.cmb_cookies.setCurrentIndex(1)

    def _browse_save_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Каталог загрузки", self.ed_save_dir.text())
        if d:
            self.ed_save_dir.setText(os.path.normpath(d))

    def set_url_and_analyze(self, url: str):
        self.ed_url.setText(url)
        self.analyze_current_url()

    def analyze_current_url(self):
        if self.probe_worker and self.probe_worker.isRunning():
            return

        url = self.ed_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Загрузчик", "Укажите URL для анализа.")
            return

        b_idx = self.cmb_cookies.currentIndex()
        cookie_txt = self.ed_cookies_txt.text().strip()
        if b_idx == 1 and not os.path.isfile(cookie_txt):
            QMessageBox.warning(
                self, "Файл cookies.txt",
                "Нажмите «Настроить Cookies» или выберите существующий файл cookies.txt."
            )
            return

        self.btn_analyze.setEnabled(False)
        self.lbl_title.setText("Опрос доступных потоков (yt-dlp -J)...")
        self.tbl_formats.setRowCount(0)

        self.probe_worker = UrlProbeWorker(url, b_idx, cookie_txt, self)
        self.probe_worker.probe_done.connect(self._on_probe_finished)
        self.probe_worker.finished.connect(self.probe_worker.deleteLater)
        self.probe_worker.start()

    def _on_probe_finished(self, info: Dict[str, Any], thumb_bytes: bytes, err: str):
        self.probe_worker = None
        self.btn_analyze.setEnabled(True)
        if err or not info:
            self.lbl_title.setText(f"Ошибка анализа: {err}")
            return

        title = info.get("title", "Без названия")
        uploader = info.get("uploader") or info.get("channel") or "Неизвестный автор"
        self.current_duration = float(info.get("duration", 0.0) or 0.0)
        views = int(info.get("view_count", 0) or 0)

        self.lbl_title.setText(title)
        self.lbl_meta.setText(
            f"Канал: {uploader}  ·  Длительность: {int(self.current_duration) // 60}м {int(self.current_duration) % 60}с  ·  "
            f"Просмотров: {views:,}"
        )

        if thumb_bytes:
            pix = QPixmap()
            if pix.loadFromData(thumb_bytes) and not pix.isNull():
                self.lbl_thumb.setPixmap(
                    pix.scaled(self.lbl_thumb.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )

        formats = info.get("formats") or []
        self.tbl_formats.setRowCount(0)
        for f in reversed(formats):
            fid = str(f.get("format_id", ""))
            ext = str(f.get("ext", ""))
            res = f.get("resolution") or f.get("format_note") or "audio only"
            fps = str(f.get("fps") or "—")
            vcodec = str(f.get("vcodec") or "none")
            acodec = str(f.get("acodec") or "none")
            sz = f.get("filesize") or f.get("filesize_approx") or 0
            sz_str = f"{sz / (1024 * 1024):.1f} МБ" if sz else "Поток"

            row = self.tbl_formats.rowCount()
            self.tbl_formats.insertRow(row)
            for col, val in enumerate([fid, ext, res, fps, vcodec, acodec, sz_str]):
                self.tbl_formats.setItem(row, col, QTableWidgetItem(val))

    def _enqueue_download(self):
        url = self.ed_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Загрузчик", "Укажите URL для скачивания.")
            return

        ytdlp = resolve_tool("yt-dlp")
        if not ytdlp:
            QMessageBox.warning(self, "yt-dlp не найден", "Установите yt-dlp в окне «CLI утилиты».")
            return

        if OutputDirectoryManager.use_custom_dir and OutputDirectoryManager.custom_dir_path:
            save_dir = os.path.normpath(OutputDirectoryManager.custom_dir_path)
        else:
            save_dir = os.path.normpath(self.ed_save_dir.text().strip() or self.download_dir)
        try:
            os.makedirs(save_dir, exist_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Каталог загрузки", f"Не удалось создать папку:\n{exc}")
            return

        task_id = str(uuid.uuid4())[:8]
        cmd = [ytdlp, "--newline", "--ignore-errors", "--encoding", "utf-8"]

        ffmpeg_path = resolve_tool("ffmpeg")
        if ffmpeg_path:
            cmd += ["--ffmpeg-location", os.path.dirname(ffmpeg_path)]

        if self.chk_playlist.isChecked():
            cmd += ["--yes-playlist", "-o", os.path.join(save_dir, "%(playlist_index)03d - %(title)s.%(ext)s")]
        else:
            cmd += ["--no-playlist", "-o", os.path.join(save_dir, "%(title)s.%(ext)s")]

        preset_idx = self.cmb_preset.currentIndex()
        sel_rows = self.tbl_formats.selectionModel().selectedRows()
        if preset_idx == 4:
            if not sel_rows:
                QMessageBox.warning(
                    self, "Выбор формата",
                    "Выбран профиль «Format ID из таблицы», но строка в таблице не выделена."
                )
                return
            row_i = sel_rows[0].row()
            fid = self.tbl_formats.item(row_i, 0).text()
            vcodec = self.tbl_formats.item(row_i, 4).text().lower()
            if vcodec == "none":
                cmd += ["-f", fid]
            else:
                cmd += ["-f", f"{fid}+bestaudio[ext=m4a]/bestaudio/best", "--merge-output-format", "mp4"]
        elif preset_idx == 0:
            cmd += [
                "-f", "bestvideo[height<=1080][vcodec^=avc1]+bestaudio[ext=m4a]/bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080]",
                "--merge-output-format", "mp4",
            ]
        elif preset_idx == 1:
            cmd += [
                "-f", "bestvideo[height<=720][vcodec^=avc1]+bestaudio[ext=m4a]/best[height<=720]",
                "--merge-output-format", "mp4",
            ]
        elif preset_idx == 3:
            cmd += ["-f", "bestaudio/best", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
        else:
            cmd += ["-f", "bestvideo+bestaudio/best", "--merge-output-format", "mp4"]

        aria2_path = resolve_tool("aria2c")
        if self.chk_aria2c.isChecked() and aria2_path:
            cmd += [
                "--external-downloader", aria2_path,
                "--external-downloader-args", "aria2c:-x 16 -s 16 -k 1M",
            ]

        sec = self.ed_section.text().strip()
        if sec:
            if not sec.startswith("*"):
                sec = f"*{sec}"
            cmd += ["--download-sections", sec]

        temp_cookie_files: List[str] = []
        cmd += build_cookie_cli_args(
            self.cmb_cookies.currentIndex(),
            self.ed_cookies_txt.text().strip(),
            runtime_tag=task_id,
            created_files=temp_cookie_files,
        )

        if self.chk_subs.isChecked():
            sub_idx = self.cmb_sub_langs.currentIndex()
            sub_lang = "ru" if sub_idx == 0 else ("en" if sub_idx == 1 else "ru,en")
            cmd += ["--write-subs", "--write-auto-subs", "--sub-langs", sub_lang, "--embed-subs"]

        sb_cats = []
        if self.chk_sb_sponsor.isChecked():
            sb_cats.append("sponsor")
        if self.chk_sb_intro.isChecked():
            sb_cats.append("intro")
        if self.chk_sb_outro.isChecked():
            sb_cats.append("outro")
        if self.chk_sb_selfpromo.isChecked():
            sb_cats.append("selfpromo")
        if sb_cats:
            cmd += ["--sponsorblock-remove", ",".join(sb_cats)]

        cmd.append(url)

        def _cleanup_cookies(_ok: bool, _log: str):
            for cf in temp_cookie_files:
                if os.path.isfile(cf):
                    try:
                        os.remove(cf)
                    except OSError:
                        pass

        spec = TaskSpec(
            task_id=task_id,
            title=f"Загрузка -> {os.path.basename(save_dir) or save_dir}",
            module_name="Загрузчик медиа",
            commands=[cmd],
            working_dir=save_dir,
            output_path=save_dir,
            expected_duration_sec=self.current_duration,
            post_callback=_cleanup_cookies if temp_cookie_files else None,
        )
        self.engine.submit_task(spec)
