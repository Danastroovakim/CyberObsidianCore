# -*- coding: utf-8 -*-
"""
mod_converter.py — Модуль 3: Конвертер документов, PDF, графики, метаданных и архивов.
Поддерживает встроенные модули Python (PyMuPDF, python-docx, Pillow, zipfile/tarfile)
и внешние CLI (Pandoc, LibreOffice, Ghostscript, ExifTool, 7-Zip).
"""

import os
import re
import csv
import html
import json
import uuid
import zipfile
import tarfile
import textwrap
import subprocess
from typing import List, Optional, Tuple

from PIL import Image, ImageOps, ExifTags
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QComboBox, QSpinBox, QTabWidget,
    QListWidget, QTableWidget, QTableWidgetItem, QHeaderView,
    QFileDialog, QMessageBox, QAbstractItemView
)

from core_engine import (
    BatchProcessEngine, TaskSpec, OutputDirectoryManager,
    resolve_tool, import_pymupdf, CREATE_NO_WINDOW
)
from ui_cyber_widgets import HoloCard, COLOR_CYAN


class _ExifInspectWorker(QThread):
    inspect_ready = Signal(int, list, str)

    def __init__(self, seq_id: int, path: str, parent=None):
        super().__init__(parent)
        self.seq_id = seq_id
        self.path = path

    def run(self):
        rows: List[Tuple[str, str]] = []
        exif_bin = resolve_tool("exiftool")
        if exif_bin:
            try:
                proc = subprocess.run(
                    [exif_bin, "-j", self.path],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=8,
                )
                arr = json.loads(proc.stdout or "[]")
                if arr and isinstance(arr[0], dict):
                    for k, v in arr[0].items():
                        rows.append((str(k), str(v)))
                    self.inspect_ready.emit(self.seq_id, rows, "")
                    return
            except Exception:
                pass

        ext = os.path.splitext(self.path)[1].lower()
        try:
            if ext == ".pdf":
                fitz = import_pymupdf()
                with fitz.open(self.path) as doc:
                    for k, v in (doc.metadata or {}).items():
                        rows.append((f"PDF:{k}", str(v)))
            else:
                with Image.open(self.path) as im:
                    exif_data = im.getexif()
                    for tag_id, val in exif_data.items():
                        tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                        rows.append((str(tag_name), str(val)))
                    for k, v in im.info.items():
                        if k != "exif":
                            rows.append((f"Info:{k}", str(v)[:200]))
            self.inspect_ready.emit(self.seq_id, rows, "")
        except Exception as exc:
            self.inspect_ready.emit(self.seq_id, [], str(exc))


class UniversalConverterModule(QWidget):
    """Конвертер документов, PDF, изображений, метаданных EXIF и архивов."""

    def __init__(self, engine: BatchProcessEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._exif_seq = 0
        self._exif_worker: Optional[_ExifInspectWorker] = None
        self._build_ui()

    def shutdown_workers(self):
        if self._exif_worker and self._exif_worker.isRunning():
            self._exif_worker.wait(2500)

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        card = HoloCard(accent_hex=COLOR_CYAN)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_docs_tab(), "Документы")
        self.tabs.addTab(self._build_pdf_tab(), "PDF")
        self.tabs.addTab(self._build_image_tab(), "Изображения")
        self.tabs.addTab(self._build_exif_tab(), "Метаданные EXIF")
        self.tabs.addTab(self._build_archive_tab(), "Архивы")

        lay.addWidget(self.tabs)
        root.addWidget(card)

    def _build_docs_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Исходный документ:"), 0, 0)
        self.ed_doc_in = QLineEdit()
        self.ed_doc_in.setPlaceholderText("DOCX, PDF, TXT, MD, HTML, EPUB, CSV, JSON...")
        btn_b = QPushButton("Выбрать…")
        btn_b.clicked.connect(self._browse_doc)
        grid.addWidget(self.ed_doc_in, 0, 1)
        grid.addWidget(btn_b, 0, 2)

        grid.addWidget(QLabel("Целевой формат:"), 1, 0)
        self.cmb_doc_out = QComboBox()
        self.cmb_doc_out.addItems(["pdf", "docx", "txt", "md", "html", "epub", "csv", "json"])
        grid.addWidget(self.cmb_doc_out, 1, 1, 1, 2)

        grid.addWidget(QLabel("Движок:"), 2, 0)
        self.cmb_doc_engine = QComboBox()
        self.cmb_doc_engine.addItems([
            "Автовыбор (встроенный Python -> Pandoc -> LibreOffice)",
            "Встроенный Python (PyMuPDF / python-docx)",
            "Pandoc CLI",
            "LibreOffice Headless (soffice)",
        ])
        grid.addWidget(self.cmb_doc_engine, 2, 1, 1, 2)

        lay.addLayout(grid)
        lay.addStretch(1)

        btn_go = QPushButton("Конвертировать документ")
        btn_go.setObjectName("CyanActionBtn")
        btn_go.setMinimumHeight(40)
        btn_go.clicked.connect(self._enqueue_doc_conversion)
        lay.addWidget(btn_go)
        return w

    def _build_pdf_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(10)
        grid.addWidget(QLabel("Операция PDF:"), 0, 0)
        self.cmb_pdf_op = QComboBox()
        self.cmb_pdf_op.addItems([
            "Сжать и оптимизировать PDF",
            "Объединить несколько PDF (Merge)",
            "Извлечь диапазон страниц (Split)",
            "Зашифровать PDF паролем (AES-256)",
            "Снять пароль / защиту PDF (Decrypt)",
            "Экспортировать страницы в PNG (300 DPI)",
        ])
        grid.addWidget(self.cmb_pdf_op, 0, 1, 1, 3)

        grid.addWidget(QLabel("Профиль сжатия (Ghostscript):"), 1, 0)
        self.cmb_gs_profile = QComboBox()
        self.cmb_gs_profile.addItem("/ebook (баланс качества и размера)", "/ebook")
        self.cmb_gs_profile.addItem("/screen (максимальное сжатие, 72 DPI)", "/screen")
        self.cmb_gs_profile.addItem("/printer (печать, 300 DPI)", "/printer")
        grid.addWidget(self.cmb_gs_profile, 1, 1)

        grid.addWidget(QLabel("Диапазон страниц:"), 1, 2)
        self.ed_pdf_pages = QLineEdit("1-5")
        self.ed_pdf_pages.setPlaceholderText("напр. 1-5 или 3")
        grid.addWidget(self.ed_pdf_pages, 1, 3)

        grid.addWidget(QLabel("Пароль PDF:"), 2, 0)
        self.ed_pdf_pwd = QLineEdit()
        self.ed_pdf_pwd.setEchoMode(QLineEdit.Password)
        self.ed_pdf_pwd.setPlaceholderText("Для шифрования или снятия пароля...")
        grid.addWidget(self.ed_pdf_pwd, 2, 1, 1, 3)

        lay.addLayout(grid)

        lay.addWidget(QLabel("Список PDF-файлов:"))
        row_lst = QHBoxLayout()
        self.lst_pdfs = QListWidget()
        col_btn = QVBoxLayout()
        btn_add_p = QPushButton("Добавить…")
        btn_add_p.clicked.connect(self._add_pdf_files)
        btn_clr_p = QPushButton("Очистить")
        btn_clr_p.clicked.connect(self.lst_pdfs.clear)
        col_btn.addWidget(btn_add_p)
        col_btn.addWidget(btn_clr_p)
        col_btn.addStretch(1)
        row_lst.addWidget(self.lst_pdfs, 1)
        row_lst.addLayout(col_btn)
        lay.addLayout(row_lst, 1)

        btn_pdf = QPushButton("Выполнить операцию PDF")
        btn_pdf.setObjectName("CyanActionBtn")
        btn_pdf.setMinimumHeight(40)
        btn_pdf.clicked.connect(self._enqueue_pdf_task)
        lay.addWidget(btn_pdf)
        return w

    def _build_image_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(10)
        grid.addWidget(QLabel("Целевой формат:"), 0, 0)
        self.cmb_img_fmt = QComboBox()
        self.cmb_img_fmt.addItems([
            "webp", "png", "jpg", "ico (мультиразмерная 256..16px)", "tiff", "bmp", "pdf"
        ])
        grid.addWidget(self.cmb_img_fmt, 0, 1)

        grid.addWidget(QLabel("Качество (1–100):"), 0, 2)
        self.spn_img_q = QSpinBox()
        self.spn_img_q.setRange(1, 100)
        self.spn_img_q.setValue(92)
        grid.addWidget(self.spn_img_q, 0, 3)

        grid.addWidget(QLabel("Размер (необязательно):"), 1, 0)
        self.ed_img_resize = QLineEdit()
        self.ed_img_resize.setPlaceholderText("напр. 1920x1080 или 50% (пусто = без изменений)")
        grid.addWidget(self.ed_img_resize, 1, 1, 1, 3)

        lay.addLayout(grid)

        lay.addWidget(QLabel("Пакетный список изображений:"))
        row_i = QHBoxLayout()
        self.lst_images = QListWidget()
        col_i = QVBoxLayout()
        btn_add_i = QPushButton("Добавить…")
        btn_add_i.clicked.connect(self._add_image_files)
        btn_clr_i = QPushButton("Очистить")
        btn_clr_i.clicked.connect(self.lst_images.clear)
        col_i.addWidget(btn_add_i)
        col_i.addWidget(btn_clr_i)
        col_i.addStretch(1)
        row_i.addWidget(self.lst_images, 1)
        row_i.addLayout(col_i)
        lay.addLayout(row_i, 1)

        btn_img = QPushButton("Конвертировать изображения")
        btn_img.setObjectName("CyanActionBtn")
        btn_img.setMinimumHeight(40)
        btn_img.clicked.connect(self._enqueue_image_batch)
        lay.addWidget(btn_img)
        return w

    def _build_exif_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        top = QHBoxLayout()
        self.ed_exif_file = QLineEdit()
        self.ed_exif_file.setPlaceholderText("Выберите изображение или PDF для просмотра и очистки метаданных...")
        btn_b = QPushButton("Выбрать и проверить…")
        btn_b.clicked.connect(self._browse_and_inspect_exif)
        top.addWidget(self.ed_exif_file, 1)
        top.addWidget(btn_b)
        lay.addLayout(top)

        self.lbl_exif_status = QLabel("Файл не выбран")
        self.lbl_exif_status.setObjectName("SubLabel")
        lay.addWidget(self.lbl_exif_status)

        self.tbl_exif = QTableWidget(0, 2)
        self.tbl_exif.setHorizontalHeaderLabels(["Тег метаданных (EXIF / XMP / GPS / PDF)", "Значение"])
        self.tbl_exif.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_exif.verticalHeader().setVisible(False)
        self.tbl_exif.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl_exif.setAlternatingRowColors(True)
        lay.addWidget(self.tbl_exif, 1)

        btn_nuke = QPushButton("Сохранить копию без метаданных")
        btn_nuke.setObjectName("DangerBtn")
        btn_nuke.setMinimumHeight(40)
        btn_nuke.clicked.connect(self._nuke_metadata)
        lay.addWidget(btn_nuke)
        return w

    def _build_archive_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(10)
        grid.addWidget(QLabel("Операция:"), 0, 0)
        self.cmb_7z_op = QComboBox()
        self.cmb_7z_op.addItems([
            "Упаковать в архив",
            "Распаковать архив (zip, 7z, tar, gz, rar)",
        ])
        grid.addWidget(self.cmb_7z_op, 0, 1)

        grid.addWidget(QLabel("Формат:"), 0, 2)
        self.cmb_7z_fmt = QComboBox()
        self.cmb_7z_fmt.addItems(["zip", "7z (требуется 7-Zip)", "tar.gz"])
        grid.addWidget(self.cmb_7z_fmt, 0, 3)

        grid.addWidget(QLabel("Файл или папка:"), 1, 0)
        self.ed_7z_target = QLineEdit()
        btn_7z_f = QPushButton("Файл…")
        btn_7z_f.clicked.connect(self._browse_7z_file)
        btn_7z_d = QPushButton("Папка…")
        btn_7z_d.clicked.connect(self._browse_7z_dir)
        grid.addWidget(self.ed_7z_target, 1, 1)
        grid.addWidget(btn_7z_f, 1, 2)
        grid.addWidget(btn_7z_d, 1, 3)

        grid.addWidget(QLabel("Пароль (AES-256 через 7-Zip):"), 2, 0)
        self.ed_7z_pwd = QLineEdit()
        self.ed_7z_pwd.setEchoMode(QLineEdit.Password)
        self.ed_7z_pwd.setPlaceholderText("Необязательно")
        grid.addWidget(self.ed_7z_pwd, 2, 1, 1, 3)

        lay.addLayout(grid)
        lay.addStretch(1)

        btn_7z_go = QPushButton("Выполнить операцию архивации")
        btn_7z_go.setObjectName("CyanActionBtn")
        btn_7z_go.setMinimumHeight(40)
        btn_7z_go.clicked.connect(self._enqueue_7z_task)
        lay.addWidget(btn_7z_go)
        return w

    def load_external_file(self, path: str):
        norm = os.path.normpath(path)
        ext = os.path.splitext(norm)[1].lower()
        if ext == ".pdf":
            self.tabs.setCurrentIndex(1)
            self.lst_pdfs.addItem(norm)
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".avif", ".heic", ".bmp", ".tiff", ".svg"):
            self.tabs.setCurrentIndex(2)
            self.lst_images.addItem(norm)
        elif ext in (".7z", ".zip", ".rar", ".tar", ".gz", ".iso"):
            self.tabs.setCurrentIndex(4)
            self.ed_7z_target.setText(norm)
            self.cmb_7z_op.setCurrentIndex(1)
        else:
            self.tabs.setCurrentIndex(0)
            self.ed_doc_in.setText(norm)

    def _browse_doc(self):
        p, _ = QFileDialog.getOpenFileName(self, "Выбор документа", "", "All Files (*.*)")
        if p:
            self.ed_doc_in.setText(os.path.normpath(p))

    def _add_pdf_files(self):
        ps, _ = QFileDialog.getOpenFileNames(self, "Выбор PDF", "", "PDF Files (*.pdf)")
        for p in ps:
            self.lst_pdfs.addItem(os.path.normpath(p))

    def _add_image_files(self):
        ps, _ = QFileDialog.getOpenFileNames(
            self, "Выбор изображений", "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tiff *.ico);;All (*.*)"
        )
        for p in ps:
            self.lst_images.addItem(os.path.normpath(p))

    def _browse_7z_file(self):
        p, _ = QFileDialog.getOpenFileName(self, "Выбор файла", "", "All Files (*.*)")
        if p:
            self.ed_7z_target.setText(os.path.normpath(p))

    def _browse_7z_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Выбор папки")
        if d:
            self.ed_7z_target.setText(os.path.normpath(d))

    def _enqueue_doc_conversion(self):
        in_path = os.path.normpath(self.ed_doc_in.text().strip()) if self.ed_doc_in.text().strip() else ""
        if not in_path or not os.path.isfile(in_path):
            QMessageBox.warning(self, "Документы", "Выберите существующий файл документа.")
            return

        target_ext = self.cmb_doc_out.currentText()
        in_ext = os.path.splitext(in_path)[1].lower().lstrip(".")
        out_path = OutputDirectoryManager.resolve_output_path(in_path, f"_converted.{target_ext}")
        eng_choice = self.cmb_doc_engine.currentIndex()

        pandoc_bin = resolve_tool("pandoc")
        soffice_bin = resolve_tool("soffice")

        native_supported_target = (
            (in_ext, target_ext) in (("csv", "json"), ("json", "csv"))
            or target_ext in ("txt", "md", "html", "docx", "pdf")
        )

        use_native = (
            eng_choice == 1
            or (in_ext, target_ext) in (("csv", "json"), ("json", "csv"))
            or (eng_choice == 0 and in_ext == "pdf" and target_ext in ("txt", "md", "html", "docx"))
            or (eng_choice == 0 and target_ext == "pdf" and not soffice_bin)
            or (eng_choice == 0 and native_supported_target and not pandoc_bin and not soffice_bin)
        )

        if use_native:
            if not native_supported_target:
                QMessageBox.warning(
                    self, "Формат не поддерживается встроенным движком",
                    f"Встроенный движок Python не поддерживает вывод в .{target_ext}.\n"
                    "Установите Pandoc или LibreOffice в окне «CLI утилиты»."
                )
                return

            def native_doc_job(report):
                report(20.0, f"Чтение .{in_ext}...")
                if (in_ext, target_ext) == ("csv", "json"):
                    with open(in_path, "r", encoding="utf-8", errors="replace") as f:
                        rows = list(csv.DictReader(f))
                    with open(out_path, "w", encoding="utf-8") as out_f:
                        json.dump(rows, out_f, ensure_ascii=False, indent=2)
                    return f"CSV -> JSON: {out_path}"

                if (in_ext, target_ext) == ("json", "csv"):
                    with open(in_path, "r", encoding="utf-8", errors="replace") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        data = [data]
                    if not (isinstance(data, list) and data and all(isinstance(row, dict) for row in data)):
                        raise ValueError("Для конвертации в CSV JSON должен быть объектом или непустым массивом объектов.")
                    fieldnames: List[str] = []
                    seen_keys = set()
                    for row in data:
                        for k in row.keys():
                            if k not in seen_keys:
                                seen_keys.add(k)
                                fieldnames.append(k)
                    with open(out_path, "w", encoding="utf-8", newline="") as out_f:
                        writer = csv.DictWriter(out_f, fieldnames=fieldnames)
                        writer.writeheader()
                        writer.writerows(data)
                    return f"JSON -> CSV: {out_path}"

                extracted_text = ""
                if in_ext == "pdf":
                    fitz = import_pymupdf()
                    with fitz.open(in_path) as doc:
                        pages_txt = []
                        total_pages = max(1, len(doc))
                        for idx, page in enumerate(doc):
                            report(20.0 + (idx / total_pages) * 55.0, f"Страница PDF {idx + 1}/{total_pages}")
                            pages_txt.append(page.get_text("text"))
                        extracted_text = "\n\n".join(pages_txt)
                elif in_ext == "docx":
                    import docx
                    d = docx.Document(in_path)
                    parts = [p.text for p in d.paragraphs]
                    for tbl in d.tables:
                        for row in tbl.rows:
                            parts.append("\t".join(cell.text.strip() for cell in row.cells))
                    extracted_text = "\n".join(parts)
                else:
                    with open(in_path, "r", encoding="utf-8", errors="replace") as f:
                        extracted_text = f.read()

                report(80.0, f"Запись .{target_ext}...")
                if target_ext in ("txt", "md"):
                    with open(out_path, "w", encoding="utf-8") as f:
                        f.write(extracted_text)
                elif target_ext == "html":
                    escaped_lines = [html.escape(ln) for ln in extracted_text.splitlines()]
                    html_body = "<br>\n".join(escaped_lines)
                    with open(out_path, "w", encoding="utf-8") as f:
                        f.write(
                            "<!DOCTYPE html><html><head><meta charset='utf-8'></head>"
                            f"<body>{html_body}</body></html>"
                        )
                elif target_ext == "docx":
                    import docx
                    d_out = docx.Document()
                    for line in extracted_text.splitlines():
                        d_out.add_paragraph(line)
                    d_out.save(out_path)
                elif target_ext == "pdf":
                    fitz = import_pymupdf()
                    with fitz.open() as pdf_out:
                        font_path = next(
                            (
                                fp for fp in (
                                    r"C:\Windows\Fonts\arial.ttf",
                                    r"C:\Windows\Fonts\segoeui.ttf",
                                    r"C:\Windows\Fonts\times.ttf",
                                ) if os.path.isfile(fp)
                            ),
                            None,
                        )
                        wrapped_lines = []
                        for raw_line in extracted_text.splitlines():
                            if not raw_line.strip():
                                wrapped_lines.append("")
                            else:
                                wrapped_lines.extend(textwrap.wrap(raw_line, width=85, break_long_words=True))
                        if not wrapped_lines:
                            wrapped_lines = [""]

                        lines_per_page = 48
                        for i in range(0, len(wrapped_lines), lines_per_page):
                            page = pdf_out.new_page()
                            if font_path:
                                page.insert_font(fontname="cyr", fontfile=font_path)
                            y = 50
                            for ln in wrapped_lines[i:i + lines_per_page]:
                                if ln:
                                    page.insert_text(
                                        (45, y), ln, fontsize=10.5,
                                        fontname="cyr" if font_path else "helv",
                                    )
                                y += 15
                        try:
                            pdf_out.subset_fonts()
                        except Exception:
                            pass
                        pdf_out.save(out_path, deflate=True)
                else:
                    raise ValueError(f"Встроенный движок не поддерживает конвертацию в .{target_ext}.")
                return f"Готово: {out_path}"

            spec = TaskSpec(
                task_id=str(uuid.uuid4())[:8],
                title=f"Документ {in_ext.upper()} -> {target_ext.upper()}",
                module_name="Конвертер файлов",
                output_path=out_path,
                native_callable=native_doc_job,
            )
            self.engine.submit_task(spec)
            return

        if eng_choice == 3 or (soffice_bin and target_ext == "pdf"):
            if not soffice_bin:
                QMessageBox.warning(self, "LibreOffice не найден", "Установите LibreOffice в окне «CLI утилиты».")
                return
            out_dir = os.path.dirname(out_path)
            base_stem = os.path.splitext(os.path.basename(in_path))[0]
            actual_out = os.path.normpath(os.path.join(out_dir, f"{base_stem}.{target_ext}"))
            if os.path.abspath(actual_out).lower() == os.path.abspath(in_path).lower():
                QMessageBox.warning(
                    self, "Совпадение путей",
                    "Входной и выходной формат совпадают в одной папке. Включите «Своя папка» в панели вывода."
                )
                return
            out_path = actual_out
            cmd = [soffice_bin, "--headless", "--convert-to", target_ext, "--outdir", out_dir, in_path]
        else:
            if not pandoc_bin:
                QMessageBox.warning(self, "Pandoc не найден", "Установите Pandoc в окне «CLI утилиты».")
                return
            cmd = [pandoc_bin, in_path, "-o", out_path]

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"Документ {in_ext.upper()} -> {target_ext.upper()}",
            module_name="Конвертер файлов",
            commands=[cmd],
            output_path=out_path,
        )
        self.engine.submit_task(spec)

    def _enqueue_pdf_task(self):
        if self.lst_pdfs.count() == 0:
            QMessageBox.warning(self, "PDF", "Добавьте хотя бы один PDF-файл в список.")
            return

        first_pdf = self.lst_pdfs.item(0).text()
        if not os.path.isfile(first_pdf):
            QMessageBox.warning(self, "PDF", f"Файл не найден:\n{first_pdf}")
            return

        op_idx = self.cmb_pdf_op.currentIndex()
        all_pdfs = [self.lst_pdfs.item(i).text() for i in range(self.lst_pdfs.count())]
        page_range_str = self.ed_pdf_pages.text().strip() or "1-1"
        pwd = self.ed_pdf_pwd.text().strip()

        if op_idx == 1 and len(all_pdfs) < 2:
            QMessageBox.warning(self, "Объединение PDF", "Добавьте минимум 2 PDF-файла для объединения.")
            return

        p_start = 0
        p_end = 0
        safe_range_tag = re.sub(r"[^\w\-]+", "_", page_range_str).strip("_") or "range"
        if op_idx == 2:
            m = re.match(r"^\s*(\d+)\s*(?:-\s*(\d+)\s*)?$", page_range_str)
            if not m:
                QMessageBox.warning(self, "Диапазон страниц", "Укажите диапазон вида «1-5» или номер страницы «3».")
                return
            p_start = max(1, int(m.group(1))) - 1
            p_end = int(m.group(2)) - 1 if m.group(2) else p_start
            if p_end < p_start:
                QMessageBox.warning(self, "Диапазон страниц", "Конечная страница не может быть меньше начальной.")
                return

        if op_idx == 3 and not pwd:
            QMessageBox.warning(self, "Шифрование PDF", "Введите пароль для шифрования PDF.")
            return

        out_map = {
            0: OutputDirectoryManager.resolve_output_path(first_pdf, "_compressed.pdf"),
            1: OutputDirectoryManager.resolve_output_path(first_pdf, "_merged.pdf"),
            2: OutputDirectoryManager.resolve_output_path(first_pdf, f"_pages_{safe_range_tag}.pdf"),
            3: OutputDirectoryManager.resolve_output_path(first_pdf, "_encrypted.pdf"),
            4: OutputDirectoryManager.resolve_output_path(first_pdf, "_unlocked.pdf"),
            5: OutputDirectoryManager.resolve_output_path(first_pdf, "_pages_png"),
        }
        out_path = out_map[op_idx]

        # Для сжатия используем Ghostscript с выбранным профилем, если установлен; иначе встроенный PyMuPDF
        if op_idx == 0:
            gs_bin = resolve_tool("gswin64c")
            gs_profile = self.cmb_gs_profile.currentData() or "/ebook"
            if gs_bin:
                cmd = [
                    gs_bin,
                    "-sDEVICE=pdfwrite",
                    "-dCompatibilityLevel=1.4",
                    f"-dPDFSETTINGS={gs_profile}",
                    "-dNOPAUSE",
                    "-dQUIET",
                    "-dBATCH",
                    f"-sOutputFile={out_path}",
                    first_pdf,
                ]
                spec = TaskSpec(
                    task_id=str(uuid.uuid4())[:8],
                    title=f"Сжатие PDF ({gs_profile}) -> {os.path.basename(out_path)}",
                    module_name="Конвертер файлов",
                    commands=[cmd],
                    output_path=out_path,
                )
                self.engine.submit_task(spec)
                return

        def native_pdf_job(report):
            fitz = import_pymupdf()

            if op_idx == 0:
                report(30.0, "Оптимизация потоков PDF (PyMuPDF)...")
                with fitz.open(first_pdf) as doc:
                    doc.save(out_path, garbage=4, deflate=True, clean=True)
                return f"PDF сжат: {out_path}"

            if op_idx == 1:
                with fitz.open() as merged:
                    for idx, p in enumerate(all_pdfs):
                        report(((idx + 1) / len(all_pdfs)) * 90.0, f"Слияние {os.path.basename(p)}...")
                        with fitz.open(p) as src:
                            merged.insert_pdf(src)
                    merged.save(out_path)
                return f"Объединено {len(all_pdfs)} файлов -> {out_path}"

            if op_idx == 2:
                with fitz.open(first_pdf) as src:
                    if p_start >= len(src):
                        raise ValueError(f"Начальная страница {p_start + 1} превышает число страниц ({len(src)}).")
                    with fitz.open() as dst:
                        dst.insert_pdf(src, from_page=p_start, to_page=min(len(src) - 1, p_end))
                        dst.save(out_path)
                return f"Страницы извлечены -> {out_path}"

            if op_idx == 3:
                with fitz.open(first_pdf) as doc:
                    doc.save(
                        out_path,
                        encryption=fitz.PDF_ENCRYPT_AES_256,
                        user_pw=pwd,
                        owner_pw=pwd,
                    )
                return f"PDF защищен AES-256 -> {out_path}"

            if op_idx == 4:
                with fitz.open(first_pdf) as doc:
                    if doc.is_encrypted and not doc.authenticate(pwd):
                        raise ValueError("Неверный пароль для расшифровки PDF.")
                    doc.save(out_path, encryption=fitz.PDF_ENCRYPT_NONE)
                return f"Защита снята -> {out_path}"

            os.makedirs(out_path, exist_ok=True)
            with fitz.open(first_pdf) as doc:
                total = max(1, len(doc))
                for i, page in enumerate(doc):
                    report(((i + 1) / total) * 95.0, f"Рендер страницы {i + 1}/{total} (300 DPI)...")
                    pix = page.get_pixmap(dpi=300)
                    pix.save(os.path.join(out_path, f"page_{i + 1:03d}.png"))
            return f"Страницы сохранены в {out_path}"

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"PDF -> {os.path.basename(out_path)}",
            module_name="Конвертер файлов",
            output_path=out_path,
            native_callable=native_pdf_job,
        )
        self.engine.submit_task(spec)

    @staticmethod
    def _parse_resize_spec(resize_str: str) -> Optional[Tuple[str, float, float]]:
        s = resize_str.strip().lower()
        if not s:
            return None
        if s.endswith("%"):
            val = float(s[:-1])
            if val <= 0:
                raise ValueError("Процент масштабирования должен быть больше 0.")
            return ("pct", val / 100.0, 0.0)
        if "x" in s:
            parts = s.replace(">", "").split("x", 1)
            w, h = int(parts[0]), int(parts[1])
            if w <= 0 or h <= 0:
                raise ValueError("Ширина и высота должны быть больше 0.")
            return ("wh", float(w), float(h))
        raise ValueError("Неверный формат размера. Используйте «1920x1080» или «50%».")

    def _enqueue_image_batch(self):
        if self.lst_images.count() == 0:
            QMessageBox.warning(self, "Изображения", "Добавьте изображения в список.")
            return

        fmt_raw = self.cmb_img_fmt.currentText().split()[0].lower()
        q_val = self.spn_img_q.value()
        resize_str = self.ed_img_resize.text().strip()
        try:
            resize_spec = self._parse_resize_spec(resize_str)
        except ValueError as exc:
            QMessageBox.warning(self, "Параметр размера", str(exc))
            return

        files = [self.lst_images.item(i).text() for i in range(self.lst_images.count())]
        last_out = OutputDirectoryManager.resolve_output_path(files[-1], f"_obsidian.{fmt_raw}")

        def native_img_job(report):
            total = len(files)
            for idx, img_path in enumerate(files):
                out_file = OutputDirectoryManager.resolve_output_path(img_path, f"_obsidian.{fmt_raw}")
                report(((idx + 1) / total) * 95.0, f"{os.path.basename(img_path)} -> .{fmt_raw}")
                with Image.open(img_path) as raw_im:
                    im = ImageOps.exif_transpose(raw_im)
                    if resize_spec:
                        kind, v1, v2 = resize_spec
                        if kind == "pct":
                            nw, nh = max(1, int(im.width * v1)), max(1, int(im.height * v1))
                        else:
                            nw, nh = int(v1), int(v2)
                        im = im.resize((nw, nh), Image.LANCZOS)

                    if fmt_raw == "ico":
                        if im.mode != "RGBA":
                            im = im.convert("RGBA")
                        im.save(
                            out_file,
                            format="ICO",
                            sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
                        )
                    elif fmt_raw in ("jpg", "jpeg"):
                        if im.mode not in ("RGB", "L"):
                            im = im.convert("RGB")
                        im.save(out_file, quality=q_val)
                    elif fmt_raw == "webp":
                        if im.mode == "P":
                            im = im.convert("RGBA")
                        im.save(out_file, quality=q_val)
                    elif fmt_raw in ("bmp", "pdf"):
                        if im.mode not in ("RGB", "L"):
                            im = im.convert("RGB")
                        im.save(out_file)
                    else:
                        im.save(out_file)
            return f"Обработано изображений: {total}"

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"Графика ({len(files)} шт. -> .{fmt_raw})",
            module_name="Конвертер файлов",
            output_path=last_out,
            native_callable=native_img_job,
        )
        self.engine.submit_task(spec)

    def _browse_and_inspect_exif(self):
        p, _ = QFileDialog.getOpenFileName(self, "Выбор файла для проверки метаданных", "", "All Files (*.*)")
        if not p:
            return
        norm = os.path.normpath(p)
        self.ed_exif_file.setText(norm)
        self.tbl_exif.setRowCount(0)
        self.lbl_exif_status.setText(f"Чтение метаданных {os.path.basename(norm)}...")

        self._exif_seq += 1
        worker = _ExifInspectWorker(self._exif_seq, norm, self)
        worker.inspect_ready.connect(self._on_exif_ready)
        worker.finished.connect(worker.deleteLater)
        self._exif_worker = worker
        worker.start()

    def _on_exif_ready(self, seq_id: int, rows: list, err: str):
        if seq_id != self._exif_seq:
            return
        self.tbl_exif.setRowCount(0)
        if err:
            self.lbl_exif_status.setText(f"Ошибка чтения тегов: {err}")
            return
        for k, v in rows:
            r = self.tbl_exif.rowCount()
            self.tbl_exif.insertRow(r)
            self.tbl_exif.setItem(r, 0, QTableWidgetItem(k))
            self.tbl_exif.setItem(r, 1, QTableWidgetItem(v))
        self.lbl_exif_status.setText(f"Найдено тегов: {len(rows)}")

    def _nuke_metadata(self):
        p = os.path.normpath(self.ed_exif_file.text().strip()) if self.ed_exif_file.text().strip() else ""
        if not p or not os.path.isfile(p):
            QMessageBox.warning(self, "Метаданные", "Выберите исходный файл.")
            return

        ext = os.path.splitext(p)[1].lower()
        out_clean = OutputDirectoryManager.resolve_output_path(p, f"_clean{ext}")
        exif_bin = resolve_tool("exiftool")

        def clean_metadata_job(report):
            report(30.0, "Очистка метаданных в безопасную копию...")
            if exif_bin:
                if os.path.isfile(out_clean):
                    os.remove(out_clean)
                proc = subprocess.run(
                    [exif_bin, "-all=", "-o", out_clean, p],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=30,
                )
                if proc.returncode == 0 and os.path.isfile(out_clean):
                    return f"Метаданные удалены (ExifTool): {out_clean}"

            if ext == ".pdf":
                fitz = import_pymupdf()
                with fitz.open(p) as doc:
                    doc.set_metadata({})
                    doc.del_xml_metadata()
                    doc.save(out_clean, garbage=4, deflate=True)
            else:
                with Image.open(p) as raw_im:
                    im = ImageOps.exif_transpose(raw_im)
                    work = im.convert("RGBA") if im.mode in ("P", "PA") else im
                    if ext in (".jpg", ".jpeg") and work.mode not in ("RGB", "L"):
                        work = work.convert("RGB")
                    clean_img = Image.frombytes(work.mode, work.size, work.tobytes())
                    if ext in (".jpg", ".jpeg", ".webp"):
                        clean_img.save(out_clean, quality=95)
                    else:
                        clean_img.save(out_clean)
            return f"Метаданные удалены: {out_clean}"

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"Очистка метаданных -> {os.path.basename(out_clean)}",
            module_name="Конвертер файлов",
            output_path=out_clean,
            native_callable=clean_metadata_job,
        )
        self.engine.submit_task(spec)

    @staticmethod
    def _safe_extract_zip(zf: zipfile.ZipFile, out_dir: str, pwd_bytes: Optional[bytes]):
        dest_root = os.path.abspath(out_dir)
        for member in zf.infolist():
            member_path = os.path.abspath(os.path.join(dest_root, member.filename))
            if not (member_path == dest_root or member_path.startswith(dest_root + os.sep)):
                raise RuntimeError(f"Обнаружен небезопасный путь в архиве: {member.filename}")
        zf.extractall(dest_root, pwd=pwd_bytes)

    def _enqueue_7z_task(self):
        raw_target = self.ed_7z_target.text().strip()
        target = os.path.normpath(raw_target) if raw_target else ""
        if not target or not os.path.exists(target):
            QMessageBox.warning(self, "Архиватор", "Укажите существующий файл или папку.")
            return

        sz_bin = resolve_tool("7z")
        pwd = self.ed_7z_pwd.text().strip()
        fmt = self.cmb_7z_fmt.currentText().split()[0]

        if self.cmb_7z_op.currentIndex() == 0:
            if fmt == "7z" and not sz_bin:
                QMessageBox.warning(
                    self, "Требуется 7-Zip",
                    "Для создания архивов .7z установите 7-Zip CLI в окне «CLI утилиты»."
                )
                return
            if pwd and not (sz_bin and fmt in ("7z", "zip")):
                QMessageBox.warning(
                    self, "Шифрование архива",
                    "Установка пароля поддерживается только для форматов 7z/zip при наличии 7-Zip CLI."
                )
                return

            out_arch = OutputDirectoryManager.resolve_output_path(target, f"_archive.{fmt}")
            if sz_bin and fmt in ("7z", "zip"):
                cmd = [sz_bin, "a", f"-t{fmt}", "-mx=9", "-mmt=on", out_arch, target]
                if pwd:
                    cmd.append(f"-p{pwd}")
                    if fmt == "7z":
                        cmd.append("-mhe=on")
                spec = TaskSpec(
                    task_id=str(uuid.uuid4())[:8],
                    title=f"Упаковка 7-Zip -> {os.path.basename(out_arch)}",
                    module_name="Конвертер файлов",
                    commands=[cmd],
                    output_path=out_arch,
                    metadata={"pwd": pwd} if pwd else {},
                )
            else:
                def native_pack(report):
                    report(30.0, f"Упаковка {os.path.basename(out_arch)}...")
                    if fmt == "tar.gz":
                        with tarfile.open(out_arch, "w:gz") as tf:
                            tf.add(target, arcname=os.path.basename(target))
                    else:
                        with zipfile.ZipFile(out_arch, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                            if os.path.isdir(target):
                                parent_dir = os.path.dirname(target)
                                all_files = [
                                    os.path.join(r, f)
                                    for r, _, fs in os.walk(target)
                                    for f in fs
                                ]
                                total = max(1, len(all_files))
                                for idx, fp in enumerate(all_files, start=1):
                                    report((idx / total) * 95.0, f"Упаковка {os.path.basename(fp)}")
                                    zf.write(fp, os.path.relpath(fp, parent_dir))
                            else:
                                zf.write(target, os.path.basename(target))
                    return f"Архив создан: {out_arch}"

                spec = TaskSpec(
                    task_id=str(uuid.uuid4())[:8],
                    title=f"Упаковка -> {os.path.basename(out_arch)}",
                    module_name="Конвертер файлов",
                    output_path=out_arch,
                    native_callable=native_pack,
                )
        else:
            out_dir = OutputDirectoryManager.resolve_output_path(target, "_unpacked")
            os.makedirs(out_dir, exist_ok=True)
            if sz_bin:
                cmd = [sz_bin, "x", target, f"-o{out_dir}", "-y"]
                if pwd:
                    cmd.append(f"-p{pwd}")
                spec = TaskSpec(
                    task_id=str(uuid.uuid4())[:8],
                    title=f"Распаковка -> {os.path.basename(out_dir)}",
                    module_name="Конвертер файлов",
                    commands=[cmd],
                    output_path=out_dir,
                    metadata={"pwd": pwd} if pwd else {},
                )
            else:
                def native_unpack(report):
                    report(40.0, "Распаковка архива...")
                    if zipfile.is_zipfile(target):
                        with zipfile.ZipFile(target, "r") as zf:
                            self._safe_extract_zip(zf, out_dir, pwd.encode("utf-8") if pwd else None)
                    elif tarfile.is_tarfile(target):
                        with tarfile.open(target, "r:*") as tf:
                            tf.extractall(out_dir, filter="data")
                    else:
                        raise RuntimeError("Для распаковки .7z/.rar установите 7-Zip в окне «CLI утилиты».")
                    return f"Распаковано в {out_dir}"

                spec = TaskSpec(
                    task_id=str(uuid.uuid4())[:8],
                    title=f"Распаковка -> {os.path.basename(out_dir)}",
                    module_name="Конвертер файлов",
                    output_path=out_dir,
                    native_callable=native_unpack,
                )

        self.engine.submit_task(spec)
