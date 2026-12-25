# -*- coding: utf-8 -*-
"""
mod_ai_lab.py — Модуль 4: Локальный ИИ (Tesseract OCR, Whisper.cpp, Real-ESRGAN / Upscayl Vulkan).
Асинхронное распознавание OCR, автоисправление и автодокачка моделей Real-ESRGAN/Upscayl,
очистка временных WAV-файлов и кадров видео при любом исходе задачи.
"""

import os
import uuid
import shutil
import zipfile
import tempfile
import threading
import urllib.request
import subprocess
from typing import Optional

import psutil
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QComboBox, QCheckBox, QTabWidget,
    QPlainTextEdit, QFileDialog, QMessageBox, QApplication
)

from core_engine import (
    APP_VERSION, BatchProcessEngine, TaskSpec, OutputDirectoryManager,
    resolve_tool, get_bin_dir, heal_realesrgan_models, find_realesrgan_models_dir,
    has_valid_ncnn_model, invalidate_tool_cache, import_pymupdf,
    resolve_github_asset_url, TOOL_REGISTRY, CREATE_NO_WINDOW
)
from ui_cyber_widgets import HoloCard, COLOR_CYAN

VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v", ".flv")
ESRGAN_DIRECT_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
CONVERTIBLE_IMAGE_EXTS = (".bmp", ".tif", ".tiff")

CUSTOM_UPSCAYL_MODELS = {
    "4x-AnimeSharp-fp16": {
        "label": "4x-AnimeSharp-fp16 (иллюстрации и аниме, ~34 МБ)",
        "param_url": "https://huggingface.co/Kim2091/AnimeSharp/resolve/main/NCNN/4x-AnimeSharp-fp16.param",
        "bin_url": "https://huggingface.co/Kim2091/AnimeSharp/resolve/main/NCNN/4x-AnimeSharp-fp16.bin",
    },
    "ultrasharp-4x": {
        "label": "4x-UltraSharp (фото и скриншоты, ~33 МБ)",
        "param_url": "https://raw.githubusercontent.com/upscayl/upscayl/main/resources/models/ultrasharp-4x.param",
        "bin_url": "https://raw.githubusercontent.com/upscayl/upscayl/main/resources/models/ultrasharp-4x.bin",
    },
}


class _OcrWorker(QThread):
    status_changed = Signal(str)
    ocr_done = Signal(str, str)

    def __init__(self, img_path: str, lang: str, parent=None):
        super().__init__(parent)
        self.img_path = img_path
        self.lang = lang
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

    def _run_tesseract(self, tess: str, path: str) -> str:
        for cmd in ([tess, path, "stdout", "-l", self.lang], [tess, path, "stdout"]):
            if self._abort:
                return ""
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
                aborted = self._abort
            if aborted:
                self.cancel()
            try:
                out, err = proc.communicate(timeout=45)
            except subprocess.TimeoutExpired:
                self.cancel()
                proc.communicate()
                raise TimeoutError("Превышено время ожидания Tesseract (45 с).")
            finally:
                with self._proc_lock:
                    if self._proc is proc:
                        self._proc = None

            if proc.returncode == 0:
                return (out or "").strip()
            last_err = (err or "").strip()
        return last_err

    def run(self):
        is_pdf = self.img_path.lower().endswith(".pdf")
        if is_pdf:
            try:
                self.status_changed.emit("Извлечение текстового слоя PDF...")
                fitz = import_pymupdf()
                with fitz.open(self.img_path) as doc:
                    txt = "\n\n".join(page.get_text("text") for page in doc)
                if txt.strip():
                    self.ocr_done.emit(txt.strip(), "")
                    return
            except Exception:
                pass

        tess = resolve_tool("tesseract")
        if not tess:
            self.ocr_done.emit(
                "",
                "Для распознавания текста со сканов и изображений установите Tesseract OCR в окне «CLI утилиты»."
            )
            return

        try:
            if is_pdf:
                fitz = import_pymupdf()
                page_texts = []
                with fitz.open(self.img_path) as doc, tempfile.TemporaryDirectory() as tmpdir:
                    total = max(1, len(doc))
                    for idx, page in enumerate(doc):
                        if self._abort:
                            return
                        self.status_changed.emit(f"Распознавание страницы {idx + 1} из {total}...")
                        pix = page.get_pixmap(dpi=220)
                        tmp_png = os.path.join(tmpdir, f"page_{idx}.png")
                        pix.save(tmp_png)
                        page_texts.append(self._run_tesseract(tess, tmp_png))
                if not self._abort:
                    self.ocr_done.emit("\n\n".join(filter(None, page_texts)), "")
            else:
                self.status_changed.emit("Распознавание текста (Tesseract OCR)...")
                text = self._run_tesseract(tess, self.img_path)
                if not self._abort:
                    self.ocr_done.emit(text, "")
        except Exception as exc:
            if not self._abort:
                self.ocr_done.emit("", str(exc))


class LocalAILabModule(QWidget):
    """Модуль локального ИИ: OCR, транскрибация Whisper и апскейл Real-ESRGAN / Upscayl."""

    def __init__(self, engine: BatchProcessEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._ocr_worker: Optional[_OcrWorker] = None
        self._download_task_ids: set[str] = set()
        self._pending_after_dl: set[str] = set()
        self.engine.task_finished.connect(self._on_engine_task_finished)
        self._build_ui()

    def shutdown_workers(self):
        if self._ocr_worker and self._ocr_worker.isRunning():
            self._ocr_worker.cancel()
            self._ocr_worker.wait(3000)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        card = HoloCard(accent_hex=COLOR_CYAN)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_ocr_tab(), "Tesseract OCR")
        self.tabs.addTab(self._build_whisper_tab(), "Субтитры (Whisper)")
        self.tabs.addTab(self._build_esrgan_tab(), "Апскейл GPU (Real-ESRGAN / Upscayl)")

        lay.addWidget(self.tabs)
        root.addWidget(card)

    def _build_ocr_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.ed_ocr_img = QLineEdit()
        self.ed_ocr_img.setPlaceholderText("Изображение, скан или PDF (PNG, JPG, WEBP, TIFF, BMP, PDF)...")
        btn_b = QPushButton("Выбрать…")
        btn_b.clicked.connect(self._browse_ocr_image)

        self.cmb_ocr_lang = QComboBox()
        self.cmb_ocr_lang.addItems(["rus+eng", "eng", "rus"])

        self.btn_ocr_run = QPushButton("Распознать текст")
        self.btn_ocr_run.setObjectName("CyanActionBtn")
        self.btn_ocr_run.clicked.connect(self._run_ocr_instant)

        top.addWidget(self.ed_ocr_img, 1)
        top.addWidget(btn_b)
        top.addWidget(QLabel("Язык:"))
        top.addWidget(self.cmb_ocr_lang)
        top.addWidget(self.btn_ocr_run)
        lay.addLayout(top)

        self.lbl_ocr_status = QLabel("Готово к распознаванию")
        self.lbl_ocr_status.setObjectName("SubLabel")
        lay.addWidget(self.lbl_ocr_status)

        self.txt_ocr_result = QPlainTextEdit()
        self.txt_ocr_result.setPlaceholderText("Распознанный текст появится здесь...")
        lay.addWidget(self.txt_ocr_result, 1)

        bot = QHBoxLayout()
        btn_copy = QPushButton("Копировать")
        btn_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.txt_ocr_result.toPlainText()))
        btn_save_txt = QPushButton("Сохранить .TXT")
        btn_save_txt.clicked.connect(self._save_ocr_txt)
        btn_save_docx = QPushButton("Экспорт в .DOCX")
        btn_save_docx.setObjectName("PurpleActionBtn")
        btn_save_docx.clicked.connect(self._save_ocr_docx)

        bot.addWidget(btn_copy)
        bot.addWidget(btn_save_txt)
        bot.addWidget(btn_save_docx)
        bot.addStretch(1)
        lay.addLayout(bot)
        return w

    def _build_whisper_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Исходный видео- или аудиофайл:"), 0, 0)
        self.ed_wh_input = QLineEdit()
        btn_b = QPushButton("Выбрать…")
        btn_b.clicked.connect(self._browse_whisper_input)
        grid.addWidget(self.ed_wh_input, 0, 1)
        grid.addWidget(btn_b, 0, 2)

        grid.addWidget(QLabel("Файл модели (.bin для whisper.cpp):"), 1, 0)
        self.ed_wh_model = QLineEdit(os.path.join(get_bin_dir(), "ggml-base.bin"))
        btn_m = QPushButton("Выбрать…")
        btn_m.clicked.connect(self._browse_whisper_model)
        grid.addWidget(self.ed_wh_model, 1, 1)
        grid.addWidget(btn_m, 1, 2)

        grid.addWidget(QLabel("Язык речи:"), 2, 0)
        self.cmb_wh_lang = QComboBox()
        self.cmb_wh_lang.addItems(["ru", "en", "auto"])
        grid.addWidget(self.cmb_wh_lang, 2, 1, 1, 2)

        self.chk_wh_burn = QCheckBox("Вшить дорожку субтитров (.SRT) в копию видеофайла через FFmpeg")
        self.chk_wh_burn.setChecked(True)
        grid.addWidget(self.chk_wh_burn, 3, 0, 1, 3)

        lay.addLayout(grid)
        lay.addStretch(1)

        btn_wh = QPushButton("Добавить транскрибацию в очередь")
        btn_wh.setObjectName("CyanActionBtn")
        btn_wh.setMinimumHeight(40)
        btn_wh.clicked.connect(self._enqueue_whisper_pipeline)
        lay.addWidget(btn_wh)
        return w

    def _build_esrgan_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Изображение или видео:"), 0, 0)
        self.ed_esr_input = QLineEdit()
        self.ed_esr_input.setPlaceholderText("JPG, PNG, WEBP, BMP, TIFF или видеофайл...")
        btn_b = QPushButton("Выбрать…")
        btn_b.clicked.connect(self._browse_esrgan_input)
        grid.addWidget(self.ed_esr_input, 0, 1)
        grid.addWidget(btn_b, 0, 2)

        grid.addWidget(QLabel("Модель апскейла:"), 1, 0)
        self.cmb_esr_model = QComboBox()
        self.cmb_esr_model.addItem(CUSTOM_UPSCAYL_MODELS["4x-AnimeSharp-fp16"]["label"], "4x-AnimeSharp-fp16")
        self.cmb_esr_model.addItem(CUSTOM_UPSCAYL_MODELS["ultrasharp-4x"]["label"], "ultrasharp-4x")
        self.cmb_esr_model.addItem("realesrgan-x4plus (универсальная, 4x)", "realesrgan-x4plus")
        self.cmb_esr_model.addItem("realesrgan-x4plus-anime (иллюстрации 6B, 4x)", "realesrgan-x4plus-anime")
        self.cmb_esr_model.addItem("realesr-animevideov3 (видео, 2x / 3x / 4x)", "realesr-animevideov3")
        self.cmb_esr_model.currentIndexChanged.connect(self._on_esrgan_model_changed)
        grid.addWidget(self.cmb_esr_model, 1, 1)

        self.btn_dl_model = QPushButton("Скачать модель")
        self.btn_dl_model.setObjectName("PurpleActionBtn")
        self.btn_dl_model.clicked.connect(self._download_selected_model)
        grid.addWidget(self.btn_dl_model, 1, 2)

        grid.addWidget(QLabel("Масштаб:"), 2, 0)
        self.cmb_esr_scale = QComboBox()
        self.cmb_esr_scale.addItems(["4", "3", "2"])
        self.cmb_esr_scale.currentIndexChanged.connect(self._refresh_esrgan_status)
        grid.addWidget(self.cmb_esr_scale, 2, 1, 1, 2)

        self.lbl_esr_hint = QLabel("")
        self.lbl_esr_hint.setObjectName("SubLabel")
        self.lbl_esr_hint.setWordWrap(True)
        grid.addWidget(self.lbl_esr_hint, 3, 0, 1, 3)

        lay.addLayout(grid)
        lay.addStretch(1)

        btn_esr = QPushButton("Запустить апскейл на GPU (Vulkan)")
        btn_esr.setObjectName("CyanActionBtn")
        btn_esr.setMinimumHeight(40)
        btn_esr.clicked.connect(self._enqueue_esrgan_task)
        lay.addWidget(btn_esr)

        self._on_esrgan_model_changed()
        return w

    def _current_esrgan_model_key(self) -> str:
        return self.cmb_esr_model.currentData() or self.cmb_esr_model.currentText()

    def _on_esrgan_model_changed(self):
        model_name = self._current_esrgan_model_key()
        cur = self.cmb_esr_scale.currentText()
        self.cmb_esr_scale.blockSignals(True)
        self.cmb_esr_scale.clear()

        if model_name in CUSTOM_UPSCAYL_MODELS or model_name == "realesr-animevideov3":
            self.cmb_esr_scale.addItems(["4", "3", "2"])
            if cur in ("4", "3", "2"):
                self.cmb_esr_scale.setCurrentText(cur)
        else:
            self.cmb_esr_scale.addItems(["4"])
        self.cmb_esr_scale.blockSignals(False)
        self._refresh_esrgan_status()

    def _refresh_esrgan_status(self):
        model_name = self._current_esrgan_model_key()
        scale = self.cmb_esr_scale.currentText() or "4"

        if model_name in CUSTOM_UPSCAYL_MODELS:
            engine_bin = resolve_tool("upscayl-bin")
            models_dir = os.path.join(get_bin_dir(), "models")
            has_weights = has_valid_ncnn_model(models_dir, model_name)
            self.btn_dl_model.setVisible(True)
            if engine_bin and has_weights:
                self.btn_dl_model.setText("Модель готова")
                self.btn_dl_model.setEnabled(False)
                self.lbl_esr_hint.setText(f"Движок Upscayl-NCNN и веса {model_name} готовы к работе.")
            else:
                self.btn_dl_model.setText("Скачать модель + движок")
                self.btn_dl_model.setEnabled(True)
                self.lbl_esr_hint.setText(
                    f"Для {model_name} требуется Upscayl-NCNN (~2.3 МБ) и веса (~34 МБ). "
                    "Можно скачать кнопкой справа или автоматически при запуске."
                )
        else:
            engine_bin = resolve_tool("realesrgan-ncnn-vulkan") or resolve_tool("upscayl-bin")
            models_dir = find_realesrgan_models_dir(engine_bin)
            stem = f"{model_name}-x{scale}" if model_name == "realesr-animevideov3" else model_name
            has_weights = has_valid_ncnn_model(models_dir, stem)
            if engine_bin and has_weights:
                self.btn_dl_model.setVisible(False)
                self.lbl_esr_hint.setText(
                    "Модели x4plus / x4plus-anime работают в 4x; realesr-animevideov3 поддерживает 2x, 3x и 4x."
                )
            else:
                self.btn_dl_model.setVisible(True)
                self.btn_dl_model.setEnabled(True)
                self.btn_dl_model.setText("Скачать Real-ESRGAN + веса")
                self.lbl_esr_hint.setText(
                    f"Не найден бинарник или веса {stem} (.param/.bin) в папке models/. "
                    "Нажмите «Скачать Real-ESRGAN + веса» или сразу «Запустить»."
                )

    @staticmethod
    def _download_atomic(url: str, dest_path: str, label: str, report_cb):
        tmp_path = f"{dest_path}.part"
        req = urllib.request.Request(url, headers={"User-Agent": f"CyberObsidianCore/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_path, "wb") as out_f:
                total = int(resp.info().get("Content-Length", 0) or 0)
                done = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = (done / total) * 100.0
                        report_cb(pct, f"Скачивание {label}: {done / 1048576:.1f} / {total / 1048576:.1f} МБ")
            if total > 0 and done < total:
                raise IOError(f"Неполная загрузка {label}: {done}/{total} байт")
            os.replace(tmp_path, dest_path)
        except Exception:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise

    def _enqueue_builtin_esrgan_download(self, auto_run_upscale: bool = False):
        bin_dir = get_bin_dir()
        models_dir = os.path.join(bin_dir, "models")
        os.makedirs(models_dir, exist_ok=True)
        task_id = str(uuid.uuid4())[:8]

        def dl_job(report):
            info = TOOL_REGISTRY["realesrgan-ncnn-vulkan"]
            tmp_zip = os.path.join(bin_dir, f"realesrgan_tmp_{task_id}.zip")
            try:
                self._download_atomic(info["direct_url"], tmp_zip, "Real-ESRGAN Vulkan", report)
                report(75.0, "Распаковка бинарника и моделей в ./bin/models...")
                with zipfile.ZipFile(tmp_zip, "r") as zf:
                    for member in zf.namelist():
                        norm = member.replace("\\", "/")
                        if norm.endswith("/"):
                            continue
                        fname = os.path.basename(norm)
                        low = fname.lower()
                        if not low.endswith((".exe", ".dll", ".bin", ".param")):
                            continue
                        if low.endswith((".bin", ".param")) or "/models/" in f"/{norm.lower()}":
                            target = os.path.join(models_dir, fname)
                        else:
                            target = os.path.join(bin_dir, fname)
                        tmp_out = f"{target}.part"
                        with zf.open(member) as src, open(tmp_out, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        os.replace(tmp_out, target)
            finally:
                if os.path.isfile(tmp_zip):
                    try:
                        os.remove(tmp_zip)
                    except OSError:
                        pass
            heal_realesrgan_models(bin_dir)
            invalidate_tool_cache("realesrgan-ncnn-vulkan")
            return "Real-ESRGAN Vulkan и стандартные модели установлены."

        self._download_task_ids.add(task_id)
        if auto_run_upscale:
            self._pending_after_dl.add(task_id)

        spec = TaskSpec(
            task_id=task_id,
            title="Установка Real-ESRGAN Vulkan + модели",
            module_name="Локальный ИИ",
            output_path=models_dir,
            native_callable=dl_job,
        )
        self.engine.submit_task(spec)

    def _enqueue_custom_model_download(self, model_key: str, auto_run_upscale: bool = False):
        cfg = CUSTOM_UPSCAYL_MODELS[model_key]
        bin_dir = get_bin_dir()
        models_dir = os.path.join(bin_dir, "models")
        os.makedirs(models_dir, exist_ok=True)
        task_id = str(uuid.uuid4())[:8]

        def dl_job(report):
            if not resolve_tool("upscayl-bin"):
                info = TOOL_REGISTRY["upscayl-bin"]
                zip_url = resolve_github_asset_url(
                    info["github_repo"], info["github_asset_keyword"], fallback_url=info["direct_url"]
                )
                tmp_zip = os.path.join(bin_dir, f"upscayl_bin_tmp_{task_id}.zip")
                try:
                    self._download_atomic(zip_url, tmp_zip, "Upscayl-NCNN", report)
                    report(50.0, "Распаковка upscayl-bin.exe в ./bin...")
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        for member in zf.namelist():
                            fname = os.path.basename(member.replace("\\", "/"))
                            if fname.lower().endswith((".exe", ".dll")):
                                target = os.path.join(bin_dir, fname)
                                tmp_out = f"{target}.part"
                                with zf.open(member) as src, open(tmp_out, "wb") as dst:
                                    shutil.copyfileobj(src, dst)
                                os.replace(tmp_out, target)
                finally:
                    if os.path.isfile(tmp_zip):
                        try:
                            os.remove(tmp_zip)
                        except OSError:
                            pass
                invalidate_tool_cache("upscayl-bin")

            param_dest = os.path.join(models_dir, f"{model_key}.param")
            bin_dest = os.path.join(models_dir, f"{model_key}.bin")
            if not (os.path.isfile(param_dest) and os.path.getsize(param_dest) > 0):
                self._download_atomic(cfg["param_url"], param_dest, f"{model_key}.param", report)
            if not (os.path.isfile(bin_dest) and os.path.getsize(bin_dest) > 0):
                self._download_atomic(cfg["bin_url"], bin_dest, f"{model_key}.bin", report)
            return f"Upscayl-NCNN и модель {model_key} готовы."

        self._download_task_ids.add(task_id)
        if auto_run_upscale:
            self._pending_after_dl.add(task_id)

        spec = TaskSpec(
            task_id=task_id,
            title=f"Скачивание модели {model_key}",
            module_name="Локальный ИИ",
            output_path=models_dir,
            native_callable=dl_job,
        )
        self.engine.submit_task(spec)

    def _download_selected_model(self):
        model_key = self._current_esrgan_model_key()
        if model_key in CUSTOM_UPSCAYL_MODELS:
            self._enqueue_custom_model_download(model_key, auto_run_upscale=False)
        else:
            self._enqueue_builtin_esrgan_download(auto_run_upscale=False)

    def _on_engine_task_finished(self, task_id: str, success: bool, _msg: str, _out: str):
        if task_id in self._download_task_ids:
            self._download_task_ids.discard(task_id)
            self._refresh_esrgan_status()
        if task_id in self._pending_after_dl:
            self._pending_after_dl.discard(task_id)
            if success:
                self._enqueue_esrgan_task()

    def _browse_ocr_image(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Выбор изображения или PDF", "", "Files (*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.pdf)"
        )
        if p:
            self.ed_ocr_img.setText(os.path.normpath(p))

    def _run_ocr_instant(self):
        if self._ocr_worker and self._ocr_worker.isRunning():
            return
        img = os.path.normpath(self.ed_ocr_img.text().strip()) if self.ed_ocr_img.text().strip() else ""
        if not img or not os.path.isfile(img):
            QMessageBox.warning(self, "OCR", "Выберите существующий файл.")
            return

        self.btn_ocr_run.setEnabled(False)
        self.lbl_ocr_status.setText("Запуск распознавания...")
        worker = _OcrWorker(img, self.cmb_ocr_lang.currentText(), self)
        worker.status_changed.connect(self.lbl_ocr_status.setText)
        worker.ocr_done.connect(self._on_ocr_done)
        worker.finished.connect(worker.deleteLater)
        self._ocr_worker = worker
        worker.start()

    def _on_ocr_done(self, text: str, err: str):
        self._ocr_worker = None
        self.btn_ocr_run.setEnabled(True)
        if err:
            self.lbl_ocr_status.setText("Ошибка распознавания")
            QMessageBox.warning(self, "OCR", err)
            return
        self.txt_ocr_result.setPlainText(text)
        self.lbl_ocr_status.setText(f"Готово · символов: {len(text)}")

    def _save_ocr_txt(self):
        default_dir = OutputDirectoryManager.resolve_output_dir()
        p, _ = QFileDialog.getSaveFileName(
            self, "Сохранить текст", os.path.join(default_dir, "ocr_result.txt"), "Text (*.txt)"
        )
        if p:
            try:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(self.txt_ocr_result.toPlainText())
            except OSError as exc:
                QMessageBox.critical(self, "Ошибка сохранения", str(exc))

    def _save_ocr_docx(self):
        default_dir = OutputDirectoryManager.resolve_output_dir()
        p, _ = QFileDialog.getSaveFileName(
            self, "Сохранить DOCX", os.path.join(default_dir, "ocr_result.docx"), "Word (*.docx)"
        )
        if not p:
            return
        try:
            import docx
            d = docx.Document()
            for line in self.txt_ocr_result.toPlainText().splitlines():
                d.add_paragraph(line)
            d.save(p)
            QMessageBox.information(self, "Экспорт DOCX", f"Документ сохранен:\n{p}")
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка DOCX", str(exc))

    def _browse_whisper_input(self):
        p, _ = QFileDialog.getOpenFileName(self, "Выбор видео или аудио", "", "Media (*.*)")
        if p:
            self.ed_wh_input.setText(os.path.normpath(p))

    def _browse_whisper_model(self):
        p, _ = QFileDialog.getOpenFileName(self, "Выбор модели ggml-*.bin", get_bin_dir(), "Model (*.bin)")
        if p:
            self.ed_wh_model.setText(os.path.normpath(p))

    def _enqueue_whisper_pipeline(self):
        in_media = os.path.normpath(self.ed_wh_input.text().strip()) if self.ed_wh_input.text().strip() else ""
        if not in_media or not os.path.isfile(in_media):
            QMessageBox.warning(self, "Whisper", "Выберите существующий медиафайл.")
            return

        ffmpeg_bin = resolve_tool("ffmpeg")
        whisper_bin = resolve_tool("whisper-cli")
        if not ffmpeg_bin or not whisper_bin:
            QMessageBox.warning(
                self, "Whisper",
                "Не найден FFmpeg или Whisper.cpp CLI. Установите их в окне «CLI утилиты»."
            )
            return

        model_path = os.path.normpath(self.ed_wh_model.text().strip()) if self.ed_wh_model.text().strip() else ""
        if not model_path or not os.path.isfile(model_path):
            QMessageBox.warning(
                self, "Модель Whisper не найдена",
                f"Файл модели не найден:\n{model_path}\n\nПереустановите Whisper.cpp CLI в «CLI утилиты» или укажите .bin файл."
            )
            return

        task_id = str(uuid.uuid4())[:8]
        lang = self.cmb_wh_lang.currentText()
        wav_16k = OutputDirectoryManager.resolve_output_path(in_media, f"_tmp_16k_{task_id}.wav")
        out_stem = OutputDirectoryManager.resolve_output_path(in_media, "_subs")
        srt_file = f"{out_stem}.srt"

        cmd_wav = [ffmpeg_bin, "-y", "-i", in_media, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav_16k]
        cmd_wh = [whisper_bin, "-m", model_path, "-l", lang, "-osrt", "-otxt", "-of", out_stem, "-f", wav_16k]
        cmds = [cmd_wav, cmd_wh]
        final_out = srt_file

        ext = os.path.splitext(in_media)[1].lower()
        if self.chk_wh_burn.isChecked() and ext in VIDEO_EXTS:
            subbed_video = OutputDirectoryManager.resolve_output_path(in_media, "_with_subs.mp4")
            audio_args = ["-c:a", "copy"] if ext in (".mp4", ".mov", ".m4v") else ["-c:a", "aac", "-b:a", "192k"]
            cmds.append(
                [ffmpeg_bin, "-y", "-i", in_media, "-i", srt_file, "-c:v", "copy"]
                + audio_args
                + ["-c:s", "mov_text", subbed_video]
            )
            final_out = subbed_video

        def _cleanup_wav(_ok: bool, _log: str):
            if os.path.isfile(wav_16k):
                try:
                    os.remove(wav_16k)
                except OSError:
                    pass

        spec = TaskSpec(
            task_id=task_id,
            title=f"Whisper -> {os.path.basename(final_out)}",
            module_name="Локальный ИИ",
            commands=cmds,
            output_path=final_out,
            post_callback=_cleanup_wav,
        )
        self.engine.submit_task(spec)

    def _browse_esrgan_input(self):
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Выбор изображения или видео",
            "",
            "Images & Video (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff *.mp4 *.mkv *.mov *.avi *.webm);;All (*.*)",
        )
        if p:
            self.ed_esr_input.setText(os.path.normpath(p))

    @staticmethod
    def _probe_video_fps(video_path: str) -> str:
        ffprobe_bin = resolve_tool("ffprobe")
        if not ffprobe_bin:
            return "30"
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin, "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=r_frame_rate",
                    "-of", "default=noprint_wrappers=1:nokey=1", video_path,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=4,
            )
            lines = (proc.stdout or "").strip().splitlines()
            rate = lines[0].strip() if lines else ""
            if "/" in rate:
                num, den = rate.split("/", 1)
                den_f = float(den)
                if den_f > 0:
                    fps_val = float(num) / den_f
                    if 1.0 <= fps_val <= 240.0:
                        return rate
            elif rate:
                fps_val = float(rate)
                if 1.0 <= fps_val <= 240.0:
                    return rate
        except Exception:
            pass
        return "30"

    def _enqueue_esrgan_task(self):
        in_path = os.path.normpath(self.ed_esr_input.text().strip()) if self.ed_esr_input.text().strip() else ""
        if not in_path or not os.path.isfile(in_path):
            QMessageBox.warning(self, "Апскейл GPU", "Выберите существующий файл.")
            return

        model = self._current_esrgan_model_key()
        scale = self.cmb_esr_scale.currentText() or "4"
        is_custom = model in CUSTOM_UPSCAYL_MODELS

        if is_custom:
            models_dir = os.path.join(get_bin_dir(), "models")
            engine_bin = resolve_tool("upscayl-bin")
            has_weights = has_valid_ncnn_model(models_dir, model)
            if not engine_bin or not has_weights:
                ans = QMessageBox.question(
                    self,
                    "Скачивание модели",
                    f"Для модели {model} нужен движок Upscayl-NCNN (~2.3 МБ) и веса (~34 МБ).\n\n"
                    "Скачать их автоматически и сразу запустить апскейл?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if ans == QMessageBox.Yes:
                    self._enqueue_custom_model_download(model, auto_run_upscale=True)
                return
            work_dir = os.path.dirname(os.path.abspath(engine_bin))
            heal_realesrgan_models(work_dir)
            extra_scale_args = ["-z", "4", "-s", scale]
        else:
            engine_bin = resolve_tool("realesrgan-ncnn-vulkan") or resolve_tool("upscayl-bin")
            models_dir = find_realesrgan_models_dir(engine_bin)
            model_stem = f"{model}-x{scale}" if model == "realesr-animevideov3" else model
            if not engine_bin or not has_valid_ncnn_model(models_dir, model_stem):
                ans = QMessageBox.question(
                    self,
                    "Отсутствуют файлы Real-ESRGAN",
                    f"Не найден бинарник Real-ESRGAN или веса {model_stem} (.param/.bin) в папке models/.\n\n"
                    "Скачать и распаковать Real-ESRGAN Vulkan (~45 МБ) автоматически и сразу запустить апскейл?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if ans == QMessageBox.Yes:
                    self._enqueue_builtin_esrgan_download(auto_run_upscale=True)
                return
            work_dir = os.path.dirname(os.path.abspath(engine_bin))
            is_upscayl_fallback = os.path.basename(engine_bin).lower().startswith("upscayl")
            if is_upscayl_fallback:
                model_z = scale if model == "realesr-animevideov3" else "4"
                extra_scale_args = ["-z", model_z, "-s", scale]
            else:
                extra_scale_args = ["-s", scale]

        ffmpeg_bin = resolve_tool("ffmpeg")
        ext = os.path.splitext(in_path)[1].lower()
        task_id = str(uuid.uuid4())[:8]

        if ext in VIDEO_EXTS:
            if not ffmpeg_bin:
                QMessageBox.warning(self, "FFmpeg не найден", "Для апскейла видео требуется FFmpeg.")
                return
            fps_str = self._probe_video_fps(in_path)
            raw_frames = OutputDirectoryManager.resolve_output_path(in_path, f"_frames_in_{task_id}")
            up_frames = OutputDirectoryManager.resolve_output_path(in_path, f"_frames_up_{task_id}")
            os.makedirs(raw_frames, exist_ok=True)
            os.makedirs(up_frames, exist_ok=True)
            out_video = OutputDirectoryManager.resolve_output_path(in_path, f"_ai_{scale}x.mp4")

            cmds = [
                [ffmpeg_bin, "-y", "-i", in_path, "-qscale:v", "2", os.path.join(raw_frames, "frame_%06d.jpg")],
                [engine_bin, "-i", raw_frames, "-o", up_frames, "-m", models_dir, "-n", model] + extra_scale_args + ["-f", "jpg", "-v"],
                [
                    ffmpeg_bin, "-y", "-framerate", fps_str,
                    "-i", os.path.join(up_frames, "frame_%06d.jpg"),
                    "-i", in_path, "-map", "0:v:0", "-map", "1:a?",
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_video,
                ],
            ]
            out_path = out_video
            cleanup_targets = (raw_frames, up_frames)
        elif ext in ESRGAN_DIRECT_IMAGE_EXTS:
            out_img = OutputDirectoryManager.resolve_output_path(in_path, f"_ai_{scale}x.png")
            cmds = [[engine_bin, "-i", in_path, "-o", out_img, "-m", models_dir, "-n", model] + extra_scale_args + ["-v"]]
            out_path = out_img
            cleanup_targets = ()
        elif ext in CONVERTIBLE_IMAGE_EXTS and ffmpeg_bin:
            tmp_png = OutputDirectoryManager.resolve_output_path(in_path, f"_tmp_{task_id}.png")
            out_img = OutputDirectoryManager.resolve_output_path(in_path, f"_ai_{scale}x.png")
            cmds = [
                [ffmpeg_bin, "-y", "-i", in_path, tmp_png],
                [engine_bin, "-i", tmp_png, "-o", out_img, "-m", models_dir, "-n", model] + extra_scale_args + ["-v"],
            ]
            out_path = out_img
            cleanup_targets = (tmp_png,)
        else:
            QMessageBox.warning(
                self, "Формат не поддерживается",
                "Поддерживаются изображения JPG, PNG, WEBP (и BMP/TIFF при наличии FFmpeg), а также видеофайлы."
            )
            return

        def _cleanup(_ok: bool, _log: str):
            for p in cleanup_targets:
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                    elif os.path.isfile(p):
                        os.remove(p)
                except OSError:
                    pass

        spec = TaskSpec(
            task_id=task_id,
            title=f"Апскейл ({model} {scale}x) -> {os.path.basename(out_path)}",
            module_name="Локальный ИИ",
            commands=cmds,
            working_dir=work_dir,
            output_path=out_path,
            post_callback=_cleanup if cleanup_targets else None,
        )
        self.engine.submit_task(spec)
