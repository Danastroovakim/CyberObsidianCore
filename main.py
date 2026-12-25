# -*- coding: utf-8 -*-
"""
main.py — Главный контроллер окна CyberObsidian Core 6.0.
Безрамочное окно с 8-направленным ресайзом, асинхронным менеджером CLI-утилит
и централизованной очередью задач.
"""

import os
import sys
import ctypes
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QEvent, QRect, QRectF, QPoint, QPointF, QSize, QThread, Signal
from PySide6.QtGui import (
    QKeySequence, QShortcut, QFont, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QStackedWidget, QFrame, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QHeaderView, QPlainTextEdit, QDialog,
    QCheckBox, QFileDialog, QMessageBox, QSizeGrip, QAbstractItemView
)

from core_engine import (
    APP_VERSION, BatchProcessEngine, TaskSpec, AutoBootstrapperThread,
    get_tools_status, verify_tool_works, TOOL_REGISTRY, get_bin_dir,
    bundle_portable_distribution
)
from ui_cyber_widgets import (
    CYBER_OBSIDIAN_QSS, FramelessTitleBar, NeonProgressBar,
    DropZoneBanner, OutputDirectoryBar, HoloCard, create_cyber_app_icon,
    apply_obsidian_palette, animate_widget_fade_in, COLOR_ACCENT, COLOR_CYAN,
    COLOR_EMERALD, COLOR_AMBER, COLOR_CRIMSON, COLOR_TEXT_MAIN, COLOR_TEXT_DIM, COLOR_INPUT
)
from mod_studio import MediaStudioModule
from mod_downloader import UltimateDownloaderModule
from mod_converter import UniversalConverterModule
from mod_ai_lab import LocalAILabModule


def make_line_icon(kind: str, color: str = COLOR_TEXT_DIM, size: int = 16) -> QIcon:
    """Минималистичные векторные иконки (толщина штриха 1.5px, 2x HiDPI)."""
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    s = float(size)
    if kind == "studio":
        p.drawRoundedRect(QRectF(2.0, 3.5, s - 4.0, s - 7.0), 2.2, 2.2)
        tri = QPainterPath(QPointF(s * 0.42, s * 0.36))
        tri.lineTo(QPointF(s * 0.64, s * 0.5))
        tri.lineTo(QPointF(s * 0.42, s * 0.64))
        tri.closeSubpath()
        p.drawPath(tri)
    elif kind == "download":
        p.drawLine(QPointF(s / 2, 2.5), QPointF(s / 2, s * 0.62))
        p.drawPolyline([QPointF(s * 0.3, s * 0.44), QPointF(s / 2, s * 0.64), QPointF(s * 0.7, s * 0.44)])
        p.drawPolyline([QPointF(2.5, s * 0.68), QPointF(2.5, s - 2.5), QPointF(s - 2.5, s - 2.5), QPointF(s - 2.5, s * 0.68)])
    elif kind == "convert":
        p.drawLine(QPointF(2.5, s * 0.35), QPointF(s - 3.5, s * 0.35))
        p.drawPolyline([QPointF(s * 0.66, s * 0.18), QPointF(s - 3.5, s * 0.35), QPointF(s * 0.66, s * 0.52)])
        p.drawLine(QPointF(s - 2.5, s * 0.68), QPointF(3.5, s * 0.68))
        p.drawPolyline([QPointF(s * 0.34, s * 0.51), QPointF(3.5, s * 0.68), QPointF(s * 0.34, s * 0.85)])
    elif kind == "ai":
        p.drawRoundedRect(QRectF(s * 0.27, s * 0.27, s * 0.46, s * 0.46), 2.0, 2.0)
        p.drawRect(QRectF(s * 0.42, s * 0.42, s * 0.16, s * 0.16))
        for t in (0.4, 0.6):
            p.drawLine(QPointF(s * t, 2.0), QPointF(s * t, s * 0.27))
            p.drawLine(QPointF(s * t, s * 0.73), QPointF(s * t, s - 2.0))
            p.drawLine(QPointF(2.0, s * t), QPointF(s * 0.27, s * t))
            p.drawLine(QPointF(s * 0.73, s * t), QPointF(s - 2.0, s * t))
    elif kind == "queue":
        for y in (0.28, 0.5, 0.72):
            p.drawPoint(QPointF(3.5, s * y))
            p.drawLine(QPointF(6.8, s * y), QPointF(s - 2.5, s * y))
    elif kind == "terminal":
        p.drawRoundedRect(QRectF(2.0, 3.0, s - 4.0, s - 6.0), 2.2, 2.2)
        p.drawPolyline([QPointF(s * 0.3, s * 0.4), QPointF(s * 0.44, s * 0.52), QPointF(s * 0.3, s * 0.64)])
        p.drawLine(QPointF(s * 0.52, s * 0.66), QPointF(s * 0.7, s * 0.66))
    elif kind == "tools":
        for y, kx in ((0.3, 0.65), (0.7, 0.35)):
            p.drawLine(QPointF(2.5, s * y), QPointF(s - 2.5, s * y))
            p.setBrush(QColor("#0E1117"))
            p.drawEllipse(QPointF(s * kx, s * y), 2.2, 2.2)
            p.setBrush(Qt.NoBrush)
    p.end()
    return QIcon(pix)


class _ToolsScanWorker(QThread):
    scan_done = Signal(dict)

    def run(self):
        self.scan_done.emit(get_tools_status())


class _SelfTestWorker(QThread):
    item_tested = Signal(int, str, bool, str, str)
    progress = Signal(float, str)
    all_done = Signal()

    def __init__(self, items: List[Tuple[int, str, str]], parent=None):
        super().__init__(parent)
        self.items = items
        self._abort = False

    def request_abort(self):
        self._abort = True

    def run(self):
        total = max(1, len(self.items))
        for idx, (row, key, path_str) in enumerate(self.items, start=1):
            if self._abort:
                break
            name = TOOL_REGISTRY.get(key, {}).get("name", key)
            self.progress.emit((idx / total) * 95.0, f"Проверка: {name}")
            ok, msg = verify_tool_works(key)
            self.item_tested.emit(row, name, ok, msg, path_str)
        self.all_done.emit()


class _PortableBundleWorker(QThread):
    progress = Signal(float, str)
    bundle_done = Signal(bool, str)

    def __init__(self, target_zip: str, parent=None):
        super().__init__(parent)
        self.target_zip = target_zip

    def run(self):
        ok, msg = bundle_portable_distribution(
            self.target_zip,
            progress_cb=lambda pct, text: self.progress.emit(pct, text),
        )
        self.bundle_done.emit(ok, msg)


class BootstrapperDialog(QDialog):
    """Асинхронный менеджер CLI-утилит, самодиагностики и сборки Portable ZIP."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.setWindowTitle(f"Менеджер CLI-утилит — CyberObsidian v{APP_VERSION}")
        self.resize(960, 580)
        self.setMinimumSize(740, 460)
        self.setStyleSheet(CYBER_OBSIDIAN_QSS)

        self.worker: Optional[AutoBootstrapperThread] = None
        self._scan_worker: Optional[_ToolsScanWorker] = None
        self._test_worker: Optional[_SelfTestWorker] = None
        self._bundle_worker: Optional[_PortableBundleWorker] = None
        self.checkboxes: Dict[str, QCheckBox] = {}
        self._status_map: Dict[str, Tuple[bool, str]] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        lbl = QLabel("Менеджер CLI-утилит и диагностика")
        lbl.setObjectName("SectionTitle")
        lay.addWidget(lbl)

        hint = QLabel(
            "Конвертация PDF, DOCX, изображений, очистка EXIF и архивы ZIP/TAR работают через встроенные модули Python. "
            "Внешние утилиты нужны для видео/аудио, загрузки потоков и локальных ИИ-моделей. "
            "Отметьте любую утилиту для установки или переустановки."
        )
        hint.setObjectName("SubLabel")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        sel_row = QHBoxLayout()
        btn_fast = QPushButton("Выбрать быстрые портативные")
        btn_fast.clicked.connect(self._select_fast_portable)
        btn_all = QPushButton("Выбрать все недостающие")
        btn_all.clicked.connect(self._select_all_missing)
        btn_none = QPushButton("Снять выделение")
        btn_none.clicked.connect(self._select_none)
        self.btn_test = QPushButton("Проверить утилиты (Self-Test)")
        self.btn_test.setObjectName("PurpleActionBtn")
        self.btn_test.clicked.connect(self._run_self_test)

        sel_row.addWidget(btn_fast)
        sel_row.addWidget(btn_all)
        sel_row.addWidget(btn_none)
        sel_row.addStretch(1)
        sel_row.addWidget(self.btn_test)
        lay.addLayout(sel_row)

        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels([
            "Выбор", "Утилита", "Пакет", "Статус", "Расположение / примечание"
        ])
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setWordWrap(False)
        self.tbl.setTextElideMode(Qt.ElideMiddle)

        header = self.tbl.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.tbl.setColumnWidth(0, 58)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.tbl.setAlternatingRowColors(True)
        lay.addWidget(self.tbl, 1)

        self.prog = NeonProgressBar()
        self.prog.set_progress(0.0, "Сканирование установленных утилит...")
        lay.addWidget(self.prog)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(120)
        self.log_box.setMaximumBlockCount(1000)
        self.log_box.setFont(QFont("Consolas", 9))
        lay.addWidget(self.log_box)

        btns = QHBoxLayout()
        self.btn_install = QPushButton("Установить выбранные")
        self.btn_install.setToolTip("Установить или переустановить отмеченные утилиты")
        self.btn_install.setObjectName("CyanActionBtn")
        self.btn_install.setMinimumHeight(36)
        self.btn_install.setEnabled(False)
        self.btn_install.clicked.connect(self._start_bootstrap)

        self.btn_stop = QPushButton("Остановить")
        self.btn_stop.setObjectName("DangerBtn")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_bootstrap)

        self.btn_bundle = QPushButton("Собрать Portable ZIP")
        self.btn_bundle.setObjectName("EmeraldActionBtn")
        self.btn_bundle.clicked.connect(self._export_portable_zip)

        btn_open_bin = QPushButton("Папка ./bin")
        btn_open_bin.clicked.connect(lambda: os.startfile(get_bin_dir()) if sys.platform == "win32" else None)

        btn_close = QPushButton("Закрыть")
        btn_close.clicked.connect(self.accept)

        btns.addWidget(self.btn_install, 2)
        btns.addWidget(self.btn_stop)
        btns.addWidget(self.btn_bundle, 1)
        btns.addWidget(btn_open_bin)
        btns.addWidget(btn_close)
        lay.addLayout(btns)

        self._start_async_scan()

    def _start_async_scan(self):
        if self._scan_worker and self._scan_worker.isRunning():
            return
        self.btn_install.setEnabled(False)
        self.btn_test.setEnabled(False)
        self._scan_worker = _ToolsScanWorker(self)
        self._scan_worker.scan_done.connect(self._on_scan_done)
        self._scan_worker.finished.connect(self._scan_worker.deleteLater)
        self._scan_worker.start()

    def _on_scan_done(self, status_map: dict):
        self._scan_worker = None
        self._refresh_table(status_map)
        self.btn_install.setEnabled(True)
        self.btn_test.setEnabled(True)
        self.prog.set_progress(0.0, "Готово к установке или проверке")

    def _refresh_table(self, status_map: dict):
        self._status_map = status_map
        self.tbl.setRowCount(0)
        self.checkboxes.clear()

        for key, (found, path_str) in status_map.items():
            info = TOOL_REGISTRY.get(key, {})
            r = self.tbl.rowCount()
            self.tbl.insertRow(r)

            chk_w = QWidget()
            chk_w.setStyleSheet("background: transparent;")
            chk_l = QHBoxLayout(chk_w)
            chk_l.setContentsMargins(0, 0, 0, 0)
            chk_l.setAlignment(Qt.AlignCenter)
            chk = QCheckBox()
            is_fast = info.get("fast_portable") == "true"
            needs_repair = (not found) and path_str.startswith("Требуется переустановка")
            chk.setChecked(needs_repair or (not found and is_fast and info.get("builtin_fallback") != "true"))
            chk_l.addWidget(chk)
            self.checkboxes[key] = chk
            self.tbl.setCellWidget(r, 0, chk_w)

            self.tbl.setItem(r, 1, QTableWidgetItem(info.get("name", key)))
            self.tbl.setItem(r, 2, QTableWidgetItem(info.get("size_hint", "")))

            if found:
                st_item = QTableWidgetItem("Установлен")
                st_item.setForeground(QColor(COLOR_EMERALD))
            elif needs_repair:
                st_item = QTableWidgetItem("Требует ремонта")
                st_item.setForeground(QColor(COLOR_CRIMSON))
            elif info.get("builtin_fallback") == "true":
                st_item = QTableWidgetItem("Встроенный")
                st_item.setForeground(QColor(COLOR_ACCENT))
            else:
                st_item = QTableWidgetItem("Не найден")
                st_item.setForeground(QColor(COLOR_AMBER))

            self.tbl.setItem(r, 3, st_item)

            path_item = QTableWidgetItem(path_str)
            path_item.setToolTip(path_str)
            self.tbl.setItem(r, 4, path_item)

    def _run_self_test(self):
        if self._test_worker and self._test_worker.isRunning():
            return
        if not self._status_map:
            return
        self.log_box.appendPlainText("\n=== Самодиагностика CLI-утилит ===")
        items_to_test: List[Tuple[int, str, str]] = []
        for row, (key, (found, path_str)) in enumerate(self._status_map.items()):
            if found or path_str.startswith("Требуется переустановка"):
                items_to_test.append((row, key, path_str))
        if not items_to_test:
            self.log_box.appendPlainText("Нет установленных внешних утилит для проверки.")
            return

        self.btn_test.setEnabled(False)
        self.btn_install.setEnabled(False)
        self._test_worker = _SelfTestWorker(items_to_test, self)
        self._test_worker.item_tested.connect(self._on_self_test_item)
        self._test_worker.progress.connect(self.prog.set_progress)
        self._test_worker.all_done.connect(self._on_self_test_done)
        self._test_worker.finished.connect(self._test_worker.deleteLater)
        self._test_worker.start()

    def _on_self_test_item(self, row: int, name: str, ok: bool, msg: str, path_str: str):
        if row < self.tbl.rowCount():
            st_item = QTableWidgetItem("Проверен" if ok else "Ошибка запуска")
            st_item.setForeground(QColor(COLOR_EMERALD if ok else COLOR_CRIMSON))
            self.tbl.setItem(row, 3, st_item)
        self.log_box.appendPlainText(f"  [{'OK' if ok else 'ERR'}] {name}: {msg}")

    def _on_self_test_done(self):
        self._test_worker = None
        self.btn_test.setEnabled(True)
        self.btn_install.setEnabled(True)
        self.prog.set_progress(100.0, "Самодиагностика завершена")

    def _select_fast_portable(self):
        for k, chk in self.checkboxes.items():
            found, path_str = self._status_map.get(k, (False, ""))
            is_fast = TOOL_REGISTRY.get(k, {}).get("fast_portable") == "true"
            needs_repair = (not found) and path_str.startswith("Требуется переустановка")
            chk.setChecked(needs_repair or (not found and is_fast))

    def _select_all_missing(self):
        for k, chk in self.checkboxes.items():
            found, _ = self._status_map.get(k, (False, ""))
            chk.setChecked(not found)

    def _select_none(self):
        for chk in self.checkboxes.values():
            chk.setChecked(False)

    def _start_bootstrap(self):
        selected = [k for k, chk in self.checkboxes.items() if chk.isChecked()]
        if not selected:
            QMessageBox.information(self, "Менеджер утилит", "Отметьте хотя бы одну утилиту для установки.")
            return
        if self.worker and self.worker.isRunning():
            return

        self.btn_install.setEnabled(False)
        self.btn_test.setEnabled(False)
        self.btn_bundle.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.worker = AutoBootstrapperThread(target_keys=selected, force_reinstall=True, parent=self)
        self.worker.progress_signal.connect(self.prog.set_progress)
        self.worker.log_signal.connect(self.log_box.appendPlainText)
        self.worker.finished_signal.connect(self._on_done)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start()

    def _stop_bootstrap(self):
        if self.worker and self.worker.isRunning():
            self.worker.request_abort()
            self.log_box.appendPlainText("[STOP] Остановка установки...")

    def _on_done(self, status_map: dict):
        self.worker = None
        self.btn_install.setEnabled(True)
        self.btn_test.setEnabled(True)
        self.btn_bundle.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._refresh_table(status_map)

    def _export_portable_zip(self):
        if self._bundle_worker and self._bundle_worker.isRunning():
            return
        p, _ = QFileDialog.getSaveFileName(
            self,
            "Сохранить Portable ZIP",
            os.path.join(os.path.expanduser("~"), "Desktop", "CyberObsidianCore_Portable.zip"),
            "ZIP Archive (*.zip)",
        )
        if not p:
            return
        self.log_box.appendPlainText(f"[BUNDLE] Упаковка портативной сборки в {p}...")
        self.btn_bundle.setEnabled(False)
        self.btn_install.setEnabled(False)
        self._bundle_worker = _PortableBundleWorker(p, self)
        self._bundle_worker.progress.connect(self.prog.set_progress)
        self._bundle_worker.bundle_done.connect(self._on_bundle_done)
        self._bundle_worker.finished.connect(self._bundle_worker.deleteLater)
        self._bundle_worker.start()

    def _on_bundle_done(self, ok: bool, msg: str):
        self._bundle_worker = None
        self.btn_bundle.setEnabled(True)
        self.btn_install.setEnabled(True)
        self.prog.set_progress(100.0 if ok else 0.0, msg)
        if ok:
            QMessageBox.information(self, "Portable ZIP готов", msg)
        else:
            QMessageBox.critical(self, "Ошибка упаковки", msg)

    def _stop_all_workers(self):
        if self.worker and self.worker.isRunning():
            self.worker.request_abort()
            self.worker.wait(4000)
        if self._test_worker and self._test_worker.isRunning():
            self._test_worker.request_abort()
            self._test_worker.wait(3000)
        if self._scan_worker and self._scan_worker.isRunning():
            self._scan_worker.wait(3000)
        if self._bundle_worker and self._bundle_worker.isRunning():
            self._bundle_worker.wait(5000)

    def done(self, result: int):
        self._stop_all_workers()
        super().done(result)


class CyberObsidianMainWindow(QMainWindow):
    """Главное безрамочное окно CyberObsidian Core с 8-направленным ресайзом."""
    RESIZE_MARGIN = 7

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"CyberObsidian Core v{APP_VERSION}")
        self.setMinimumSize(960, 600)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window | Qt.WindowMinMaxButtonsHint)
        self.setStyleSheet(CYBER_OBSIDIAN_QSS)
        self.setMouseTracking(True)

        self._resizing = False
        self._resize_edges = Qt.Edges()
        self._resize_start_pos = QPoint()
        self._resize_start_geom = QRect()

        self.engine = BatchProcessEngine(max_concurrent=2)
        self.task_rows: Dict[str, int] = {}
        self.task_controls: Dict[str, Tuple[QPushButton, QPushButton, QPushButton]] = {}
        self._nav_specs: List[Tuple[str, str, int]] = []

        self._build_layout()
        self._connect_engine_signals()
        self._fit_to_user_screen()

        self.shortcut_paste = QShortcut(QKeySequence("Ctrl+V"), self)
        self.shortcut_paste.activated.connect(self._handle_clipboard_paste)

    def _fit_to_user_screen(self):
        screen = QApplication.primaryScreen()
        if not screen:
            self.resize(1280, 800)
            return

        avail = screen.availableGeometry()
        target_w = min(1380, int(avail.width() * 0.88))
        target_h = min(860, int(avail.height() * 0.88))
        target_w = max(self.minimumWidth(), target_w)
        target_h = max(self.minimumHeight(), target_h)

        self.resize(target_w, target_h)
        x = avail.x() + (avail.width() - target_w) // 2
        y = avail.y() + (avail.height() - target_h) // 2
        self.move(max(avail.x(), x), max(avail.y(), y))

    def _build_layout(self):
        central = QWidget()
        central.setMouseTracking(True)
        self.setCentralWidget(central)
        main_vbox = QVBoxLayout(central)
        main_vbox.setContentsMargins(4, 4, 4, 4)
        main_vbox.setSpacing(0)

        self.titlebar = FramelessTitleBar(self)
        self.titlebar.btn_tools.setIcon(make_line_icon("tools", COLOR_TEXT_DIM, 15))
        self.titlebar.btn_tools.setIconSize(QSize(15, 15))
        self.titlebar.bootstrap_requested.connect(self._open_bootstrapper)
        main_vbox.addWidget(self.titlebar)

        body_hbox = QHBoxLayout()
        body_hbox.setContentsMargins(0, 0, 0, 0)
        body_hbox.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("SideBar")
        sidebar.setFixedWidth(236)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(10, 12, 10, 12)
        sb_lay.setSpacing(4)

        lbl_nav = QLabel("Модули")
        lbl_nav.setStyleSheet(
            f"color: {COLOR_TEXT_DIM}; font-size: 11px; font-weight: 600; padding: 2px 6px 6px 6px;"
        )
        sb_lay.addWidget(lbl_nav)

        self.nav_buttons: List[QPushButton] = []
        self._nav_specs = [
            ("studio", "Видео и аудио", 0),
            ("download", "Загрузчик медиа", 1),
            ("convert", "Конвертер файлов", 2),
            ("ai", "Локальный ИИ", 3),
            ("queue", "Очередь задач", 4),
        ]
        for icon_kind, text, idx in self._nav_specs:
            btn = QPushButton(f"  {text}")
            btn.setObjectName("NavTabBtn")
            btn.setIcon(make_line_icon(icon_kind, COLOR_TEXT_DIM, 16))
            btn.setIconSize(QSize(16, 16))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, i=idx: self.switch_module(i))
            sb_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        sb_lay.addStretch(1)

        self.btn_toggle_hud = QPushButton("  Консоль CLI")
        self.btn_toggle_hud.setObjectName("PurpleActionBtn")
        self.btn_toggle_hud.setIcon(make_line_icon("terminal", COLOR_TEXT_DIM, 15))
        self.btn_toggle_hud.setIconSize(QSize(15, 15))
        self.btn_toggle_hud.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_hud.clicked.connect(self._toggle_cli_hud)
        sb_lay.addWidget(self.btn_toggle_hud)

        lbl_footer = QLabel("PDF, DOCX, изображения и ZIP\nдоступны без внешних утилит")
        lbl_footer.setObjectName("SubLabel")
        lbl_footer.setStyleSheet(f"color: #566074; font-size: 11px; padding: 6px 4px 0px 4px;")
        sb_lay.addWidget(lbl_footer)

        body_hbox.addWidget(sidebar)

        work_col = QVBoxLayout()
        work_col.setContentsMargins(8, 6, 8, 4)
        work_col.setSpacing(6)

        self.drop_banner = DropZoneBanner()
        self.drop_banner.files_dropped.connect(self._route_dropped_items)
        self.drop_banner.paste_requested.connect(self._handle_clipboard_paste)
        work_col.addWidget(self.drop_banner)

        self.output_bar = OutputDirectoryBar()
        work_col.addWidget(self.output_bar)

        self.stack = QStackedWidget()
        self.mod_studio = MediaStudioModule(self.engine)
        self.mod_downloader = UltimateDownloaderModule(self.engine)
        self.mod_converter = UniversalConverterModule(self.engine)
        self.mod_ai = LocalAILabModule(self.engine)
        self.mod_queue = self._build_batch_queue_page()

        self.stack.addWidget(self.mod_studio)
        self.stack.addWidget(self.mod_downloader)
        self.stack.addWidget(self.mod_converter)
        self.stack.addWidget(self.mod_ai)
        self.stack.addWidget(self.mod_queue)
        work_col.addWidget(self.stack, 1)

        bottom_bar = QHBoxLayout()
        bottom_bar.setContentsMargins(0, 0, 0, 0)
        bottom_bar.setSpacing(6)
        self.global_progress = NeonProgressBar()
        bottom_bar.addWidget(self.global_progress, 1)

        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(16, 16)
        self.size_grip.setToolTip("Изменить размер окна")
        bottom_bar.addWidget(self.size_grip, 0, Qt.AlignBottom | Qt.AlignRight)
        work_col.addLayout(bottom_bar)

        self.hud_frame = self._build_cli_hud_drawer()
        work_col.addWidget(self.hud_frame)

        body_hbox.addLayout(work_col, 1)
        main_vbox.addLayout(body_hbox, 1)

        self.switch_module(0)

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange and hasattr(self, "titlebar"):
            self.titlebar.sync_maximize_icon()
        super().changeEvent(event)

    def leaveEvent(self, event):
        if not self._resizing:
            self.unsetCursor()
        super().leaveEvent(event)

    # --- 8-направленный ресайз безрамочного окна ---
    def _detect_resize_edges(self, pos: QPoint) -> Qt.Edges:
        edges = Qt.Edges()
        m = self.RESIZE_MARGIN
        w, h = self.width(), self.height()

        if pos.x() <= m:
            edges |= Qt.LeftEdge
        elif pos.x() >= w - m:
            edges |= Qt.RightEdge

        if pos.y() <= m:
            edges |= Qt.TopEdge
        elif pos.y() >= h - m:
            edges |= Qt.BottomEdge

        return edges

    def _update_cursor_for_edges(self, edges: Qt.Edges):
        if edges == (Qt.LeftEdge | Qt.TopEdge) or edges == (Qt.RightEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edges == (Qt.RightEdge | Qt.TopEdge) or edges == (Qt.LeftEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edges & (Qt.LeftEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edges & (Qt.TopEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self.isMaximized():
            edges = self._detect_resize_edges(event.position().toPoint())
            if edges:
                win_handle = self.windowHandle()
                if win_handle and win_handle.startSystemResize(edges):
                    event.accept()
                    return
                self._resizing = True
                self._resize_edges = edges
                self._resize_start_pos = event.globalPosition().toPoint()
                self._resize_start_geom = self.geometry()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.isMaximized():
            self.unsetCursor()
            super().mouseMoveEvent(event)
            return

        if self._resizing:
            delta = event.globalPosition().toPoint() - self._resize_start_pos
            g = QRect(self._resize_start_geom)
            min_w, min_h = self.minimumWidth(), self.minimumHeight()

            if self._resize_edges & Qt.LeftEdge:
                new_left = g.left() + delta.x()
                if g.right() - new_left >= min_w:
                    g.setLeft(new_left)
            elif self._resize_edges & Qt.RightEdge:
                g.setWidth(max(min_w, g.width() + delta.x()))

            if self._resize_edges & Qt.TopEdge:
                new_top = g.top() + delta.y()
                if g.bottom() - new_top >= min_h:
                    g.setTop(new_top)
            elif self._resize_edges & Qt.BottomEdge:
                g.setHeight(max(min_h, g.height() + delta.y()))

            self.setGeometry(g)
            event.accept()
            return

        edges = self._detect_resize_edges(event.position().toPoint())
        self._update_cursor_for_edges(edges)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._resizing:
            self._resizing = False
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _build_batch_queue_page(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        card = HoloCard(accent_hex=COLOR_CYAN)
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(12, 12, 12, 12)
        c_lay.setSpacing(8)

        lbl = QLabel("Очередь фоновых задач")
        lbl.setObjectName("SectionTitle")
        c_lay.addWidget(lbl)

        self.tbl_queue = QTableWidget(0, 6)
        self.tbl_queue.setHorizontalHeaderLabels([
            "ID", "Модуль", "Задача", "Прогресс", "Статус", "Управление"
        ])
        self.tbl_queue.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl_queue.verticalHeader().setVisible(False)
        self.tbl_queue.setWordWrap(False)
        hdr = self.tbl_queue.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.Fixed)
        self.tbl_queue.setColumnWidth(5, 160)
        self.tbl_queue.setAlternatingRowColors(True)
        c_lay.addWidget(self.tbl_queue, 1)

        lay.addWidget(card)
        return w

    def _build_cli_hud_drawer(self) -> QFrame:
        frame = HoloCard(accent_hex=COLOR_CYAN)
        frame.setFixedHeight(190)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        top = QHBoxLayout()
        lbl = QLabel("Консоль CLI и вывод процессов")
        lbl.setObjectName("SectionTitle")
        top.addWidget(lbl)
        top.addStretch(1)

        btn_copy_cmd = QPushButton("Копировать команду")
        btn_copy_cmd.clicked.connect(lambda: QApplication.clipboard().setText(self.ed_cmd_preview.toPlainText()))
        btn_clear_log = QPushButton("Очистить вывод")
        btn_clear_log.clicked.connect(lambda: self.txt_cli_stream.clear())
        top.addWidget(btn_copy_cmd)
        top.addWidget(btn_clear_log)
        lay.addLayout(top)

        self.ed_cmd_preview = QPlainTextEdit()
        self.ed_cmd_preview.setReadOnly(True)
        self.ed_cmd_preview.setMaximumHeight(34)
        self.ed_cmd_preview.setFont(QFont("Consolas", 9))
        self.ed_cmd_preview.setStyleSheet(f"color: {COLOR_TEXT_MAIN}; background-color: {COLOR_INPUT};")
        self.ed_cmd_preview.setPlainText("$ Ожидание запуска задачи...")
        lay.addWidget(self.ed_cmd_preview)

        self.txt_cli_stream = QPlainTextEdit()
        self.txt_cli_stream.setReadOnly(True)
        self.txt_cli_stream.setMaximumBlockCount(2000)
        self.txt_cli_stream.setFont(QFont("Consolas", 9))
        self.txt_cli_stream.setStyleSheet(f"color: {COLOR_TEXT_DIM}; background-color: {COLOR_INPUT};")
        lay.addWidget(self.txt_cli_stream, 1)

        frame.setVisible(False)
        return frame

    def _toggle_cli_hud(self):
        vis = not self.hud_frame.isVisible()
        self.hud_frame.setVisible(vis)
        self.btn_toggle_hud.setText("  Скрыть консоль" if vis else "  Консоль CLI")
        self.btn_toggle_hud.setIcon(make_line_icon("terminal", COLOR_ACCENT if vis else COLOR_TEXT_DIM, 15))

    def switch_module(self, index: int):
        self.stack.setCurrentIndex(index)
        animate_widget_fade_in(self.stack.currentWidget())
        for i, btn in enumerate(self.nav_buttons):
            active = (i == index)
            icon_kind = self._nav_specs[i][0]
            btn.setIcon(make_line_icon(icon_kind, COLOR_ACCENT if active else COLOR_TEXT_DIM, 16))
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _handle_clipboard_paste(self):
        text = QApplication.clipboard().text().strip()
        if text:
            self._route_dropped_items([text])

    def _route_dropped_items(self, items: list):
        if not items:
            return
        first = str(items[0]).strip().strip('"')
        if not first:
            return
        if first.startswith(("http://", "https://", "www.")):
            self.switch_module(1)
            self.mod_downloader.set_url_and_analyze(first)
            return

        if not os.path.exists(first):
            return

        ext = os.path.splitext(first)[1].lower()
        if ext in (".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"):
            self.switch_module(0)
            self.mod_studio.load_file(first)
        else:
            self.switch_module(2)
            for path in items:
                p = str(path).strip().strip('"')
                if os.path.exists(p):
                    self.mod_converter.load_external_file(p)

    def _open_bootstrapper(self):
        dlg = BootstrapperDialog(self)
        dlg.exec()

    def _connect_engine_signals(self):
        self.engine.task_added.connect(self._on_task_added)
        self.engine.task_started.connect(self._on_task_started)
        self.engine.task_progress.connect(self._on_task_progress)
        self.engine.task_log.connect(self._on_task_log)
        self.engine.task_finished.connect(self._on_task_finished)
        self.engine.active_count_changed.connect(self.titlebar.waveform.set_active_tasks)

    def _on_task_added(self, spec: TaskSpec):
        row = self.tbl_queue.rowCount()
        self.tbl_queue.insertRow(row)
        self.tbl_queue.setRowHeight(row, 34)
        self.task_rows[spec.task_id] = row

        self.tbl_queue.setItem(row, 0, QTableWidgetItem(spec.task_id))
        self.tbl_queue.setItem(row, 1, QTableWidgetItem(spec.module_name))
        self.tbl_queue.setItem(row, 2, QTableWidgetItem(spec.title))
        self.tbl_queue.setItem(row, 3, QTableWidgetItem("0.0% · В очереди"))
        self.tbl_queue.setItem(row, 4, QTableWidgetItem("В очереди"))

        ctrl_w = QWidget()
        ctrl_w.setStyleSheet("background: transparent;")
        ctrl_l = QHBoxLayout(ctrl_w)
        ctrl_l.setContentsMargins(4, 2, 4, 2)
        ctrl_l.setSpacing(4)

        btn_pause = QPushButton("II")
        btn_pause.setFixedSize(28, 24)
        btn_pause.setStyleSheet("padding: 0px; font-size: 11px;")
        btn_pause.setToolTip("Приостановить процесс")
        btn_pause.clicked.connect(lambda _, tid=spec.task_id: self.engine.pause_task(tid))

        btn_resume = QPushButton("▶")
        btn_resume.setFixedSize(28, 24)
        btn_resume.setStyleSheet("padding: 0px; font-size: 10px;")
        btn_resume.setToolTip("Возобновить процесс")
        btn_resume.clicked.connect(lambda _, tid=spec.task_id: self.engine.resume_task(tid))

        btn_open = QPushButton("Папка")
        btn_open.setFixedHeight(24)
        btn_open.setStyleSheet("padding: 0px 8px; font-size: 11px;")
        btn_open.setToolTip("Открыть каталог результата")
        btn_open.clicked.connect(lambda _, p=spec.output_path: self._open_result_dir(p))

        btn_kill = QPushButton("✕")
        btn_kill.setObjectName("DangerBtn")
        btn_kill.setFixedSize(28, 24)
        btn_kill.setStyleSheet("padding: 0px; font-size: 11px;")
        btn_kill.setToolTip("Отменить задачу")
        btn_kill.clicked.connect(lambda _, tid=spec.task_id: self.engine.cancel_task(tid))

        ctrl_l.addWidget(btn_pause)
        ctrl_l.addWidget(btn_resume)
        ctrl_l.addWidget(btn_open)
        ctrl_l.addWidget(btn_kill)
        self.tbl_queue.setCellWidget(row, 5, ctrl_w)
        self.task_controls[spec.task_id] = (btn_pause, btn_resume, btn_kill)

        self.global_progress.set_progress(1.0, f"В очереди: {spec.title}")

    @staticmethod
    def _open_result_dir(path: str):
        if sys.platform != "win32" or not path:
            return
        target = path if os.path.isdir(path) else os.path.dirname(path)
        if target and os.path.exists(target):
            try:
                os.startfile(target)
            except OSError:
                pass

    def _on_task_started(self, task_id: str, cmd_str: str):
        self.ed_cmd_preview.setPlainText(f"$ {cmd_str}")
        row = self.task_rows.get(task_id)
        if row is not None:
            st = QTableWidgetItem("Выполняется")
            st.setForeground(QColor(COLOR_ACCENT))
            self.tbl_queue.setItem(row, 4, st)

    def _on_task_progress(self, task_id: str, pct: float, metrics: str):
        self.global_progress.set_progress(pct, f"[{task_id}] {metrics}")
        row = self.task_rows.get(task_id)
        if row is not None:
            self.tbl_queue.setItem(row, 3, QTableWidgetItem(f"{pct:5.1f}% · {metrics}"))

    def _on_task_log(self, task_id: str, line: str):
        self.txt_cli_stream.appendPlainText(f"[{task_id}] {line}")

    def _on_task_finished(self, task_id: str, success: bool, msg: str, out_path: str):
        row = self.task_rows.get(task_id)
        if row is not None:
            item = QTableWidgetItem("Готово" if success else "Ошибка")
            item.setForeground(QColor(COLOR_EMERALD if success else COLOR_CRIMSON))
            self.tbl_queue.setItem(row, 4, item)
            self.tbl_queue.setItem(row, 3, QTableWidgetItem(msg[:100]))

        ctrls = self.task_controls.pop(task_id, None)
        if ctrls:
            for b in ctrls:
                b.setEnabled(False)

        if success:
            self.global_progress.set_progress(100.0, f"Выполнено: {os.path.basename(out_path)}")
        else:
            self.global_progress.set_progress(0.0, f"Ошибка [{task_id}]: {msg[:70]}")

    def closeEvent(self, event):
        self.titlebar.stop_telemetry()
        self.engine.queue.clear()
        for worker in list(self.engine.active_workers.values()):
            worker.kill_process_tree()
        for worker in self.engine.findChildren(QThread):
            if worker.isRunning():
                worker.wait(3000)
        for mod in (self.mod_studio, self.mod_downloader, self.mod_converter, self.mod_ai):
            if hasattr(mod, "shutdown_workers"):
                mod.shutdown_workers()
        super().closeEvent(event)


def main():
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"CyberObsidian.Core.v{APP_VERSION}")
        except Exception:
            pass

    get_bin_dir()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    apply_obsidian_palette(app)
    app.setApplicationName("CyberObsidianCore")

    app_icon = create_cyber_app_icon()
    app.setWindowIcon(app_icon)

    win = CyberObsidianMainWindow()
    win.setWindowIcon(app_icon)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
