# -*- coding: utf-8 -*-
"""
mod_studio.py — Модуль 1: Видео и аудио студия (FFmpeg + FFprobe).
Асинхронное определение аппаратных энкодеров и метаданных, валидация таймкодов,
корректные флаги NVENC / AMF / QSV и безопасная очистка временных файлов склейки.
"""

import os
import re
import uuid
import json
import subprocess
from typing import Dict, List, Optional

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QLineEdit, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox,
    QFileDialog, QTreeWidget, QTreeWidgetItem, QTabWidget, QListWidget, QMessageBox
)

from core_engine import (
    BatchProcessEngine, TaskSpec, OutputDirectoryManager,
    resolve_tool, detect_gpu_encoders, CREATE_NO_WINDOW
)
from ui_cyber_widgets import HoloCard, COLOR_CYAN

_RE_TIMESTAMP = re.compile(r"^\d+(?::\d{1,2}){0,2}(?:\.\d+)?$")


class _GpuProbeWorker(QThread):
    encoders_ready = Signal(dict)

    def run(self):
        self.encoders_ready.emit(detect_gpu_encoders(probe_hardware=True))


class _MediaProbeWorker(QThread):
    probe_ready = Signal(int, str, dict, float, str)

    def __init__(self, seq_id: int, path: str, parent=None):
        super().__init__(parent)
        self.seq_id = seq_id
        self.path = path

    def run(self):
        data: dict = {}
        duration = 0.0
        err_msg = ""

        ffprobe_bin = resolve_tool("ffprobe")
        if ffprobe_bin:
            try:
                proc = subprocess.run(
                    [
                        ffprobe_bin, "-v", "quiet",
                        "-print_format", "json",
                        "-show_format", "-show_streams", self.path,
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=8,
                )
                data = json.loads(proc.stdout or "{}")
                fmt = data.get("format", {})
                duration = float(fmt.get("duration", 0.0) or 0.0)
            except Exception as exc:
                err_msg = str(exc)

        if duration <= 0:
            ffmpeg_bin = resolve_tool("ffmpeg")
            if ffmpeg_bin and os.path.isfile(self.path):
                try:
                    proc = subprocess.run(
                        [ffmpeg_bin, "-hide_banner", "-i", self.path],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        stdin=subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                        timeout=6,
                    )
                    m = re.search(r"Duration:\s*(\d{2}):(\d{2}):(\d{2})\.(\d{2})", proc.stderr + proc.stdout)
                    if m:
                        h, m_, s, cs = m.groups()
                        duration = int(h) * 3600 + int(m_) * 60 + int(s) + int(cs) / 100.0
                except Exception:
                    pass

        self.probe_ready.emit(self.seq_id, self.path, data, duration, err_msg)


class MediaStudioModule(QWidget):
    """Студия обработки видео и аудио на базе FFmpeg и FFprobe."""

    def __init__(self, engine: BatchProcessEngine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.current_file: str = ""
        self.media_duration: float = 0.0
        self._probe_seq = 0
        self._user_picked_hw = False
        self._gpu_worker: Optional[_GpuProbeWorker] = None
        self._probe_worker: Optional[_MediaProbeWorker] = None
        self.gpu_encoders: Dict[str, List[str]] = {
            "CPU (Software)": ["libx264", "libx265", "libsvtav1", "libvpx-vp9"],
        }
        self._build_ui()
        self._start_gpu_probe()

    def shutdown_workers(self):
        if self._gpu_worker and self._gpu_worker.isRunning():
            self._gpu_worker.wait(2500)
        if self._probe_worker and self._probe_worker.isRunning():
            self._probe_worker.wait(2500)

    def _start_gpu_probe(self):
        self._gpu_worker = _GpuProbeWorker(self)
        self._gpu_worker.encoders_ready.connect(self._on_gpu_encoders_ready)
        self._gpu_worker.finished.connect(self._gpu_worker.deleteLater)
        self._gpu_worker.start()

    def _on_gpu_encoders_ready(self, encoders: Dict[str, List[str]]):
        self._gpu_worker = None
        self.gpu_encoders = encoders
        prev_fam = self.cmb_hw_family.currentData()

        self.cmb_hw_family.blockSignals(True)
        self.cmb_hw_family.clear()
        preferred_gpu_idx = 0
        for fam, encs in self.gpu_encoders.items():
            if encs:
                self.cmb_hw_family.addItem(fam, fam)
                if fam in ("NVIDIA NVENC", "AMD AMF", "Intel QSV") and preferred_gpu_idx == 0:
                    preferred_gpu_idx = self.cmb_hw_family.count() - 1

        if self._user_picked_hw and prev_fam:
            idx = self.cmb_hw_family.findData(prev_fam)
            self.cmb_hw_family.setCurrentIndex(idx if idx >= 0 else 0)
        else:
            self.cmb_hw_family.setCurrentIndex(preferred_gpu_idx)
        self.cmb_hw_family.blockSignals(False)
        self._update_encoder_list()

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(10)

        left_card = HoloCard(accent_hex=COLOR_CYAN)
        left_card.setMinimumWidth(340)
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_layout.setSpacing(8)

        lbl_insp = QLabel("Инспектор медиа (FFprobe)")
        lbl_insp.setObjectName("SectionTitle")
        left_layout.addWidget(lbl_insp)

        file_row = QHBoxLayout()
        self.ed_input = QLineEdit()
        self.ed_input.setPlaceholderText("Путь к видео- или аудиофайлу...")
        self.ed_input.editingFinished.connect(self._on_input_editing_finished)
        btn_browse = QPushButton("Обзор…")
        btn_browse.clicked.connect(self._browse_input_file)
        file_row.addWidget(self.ed_input, 1)
        file_row.addWidget(btn_browse)
        left_layout.addLayout(file_row)

        self.lbl_summary = QLabel("Файл не выбран")
        self.lbl_summary.setObjectName("SubLabel")
        self.lbl_summary.setWordWrap(True)
        left_layout.addWidget(self.lbl_summary)

        self.tree_probe = QTreeWidget()
        self.tree_probe.setHeaderLabels(["Параметр / поток", "Значение"])
        self.tree_probe.setColumnWidth(0, 170)
        left_layout.addWidget(self.tree_probe, 1)

        root.addWidget(left_card, 2)

        right_card = HoloCard(accent_hex=COLOR_CYAN)
        right_layout = QVBoxLayout(right_card)
        right_layout.setContentsMargins(10, 10, 10, 10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_video_tab(), "Видео и обрезка")
        self.tabs.addTab(self._build_audio_tab(), "Аудио")
        self.tabs.addTab(self._build_special_tab(), "Спец-операции")
        right_layout.addWidget(self.tabs)

        root.addWidget(right_card, 3)

    def _build_video_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(3, 1)
        grid.setColumnMinimumWidth(3, 130)

        grid.addWidget(QLabel("Начало обрезки (-ss):"), 0, 0)
        self.ed_trim_start = QLineEdit("00:00:00")
        self.ed_trim_start.textChanged.connect(self._update_bitrate_preview)
        grid.addWidget(self.ed_trim_start, 0, 1)

        grid.addWidget(QLabel("Конец обрезки (-to):"), 0, 2)
        self.ed_trim_end = QLineEdit("")
        self.ed_trim_end.setPlaceholderText("пусто = до конца (напр. 00:02:30)")
        self.ed_trim_end.textChanged.connect(self._update_bitrate_preview)
        grid.addWidget(self.ed_trim_end, 0, 3)

        self.chk_stream_copy = QCheckBox("Быстрая обрезка без перекодирования (-c copy)")
        self.chk_stream_copy.toggled.connect(self._on_stream_copy_toggled)
        grid.addWidget(self.chk_stream_copy, 1, 0, 1, 4)

        grid.addWidget(QLabel("Движок кодирования:"), 2, 0)
        self.cmb_hw_family = QComboBox()
        for fam, encs in self.gpu_encoders.items():
            if encs:
                self.cmb_hw_family.addItem(fam, fam)
        self.cmb_hw_family.activated.connect(self._on_user_picked_hw)
        self.cmb_hw_family.currentIndexChanged.connect(self._update_encoder_list)
        grid.addWidget(self.cmb_hw_family, 2, 1)

        grid.addWidget(QLabel("Видеокодек:"), 2, 2)
        self.cmb_encoder = QComboBox()
        grid.addWidget(self.cmb_encoder, 2, 3)
        self._update_encoder_list()

        grid.addWidget(QLabel("Разрешение:"), 3, 0)
        self.cmb_resolution = QComboBox()
        self.cmb_resolution.addItems([
            "Исходное",
            "3840x2160 (4K UHD)",
            "2560x1440 (2K QHD)",
            "1920x1080 (1080p)",
            "1280x720 (720p)",
            "854x480 (480p)",
            "Своя ширина (с сохр. пропорций)",
        ])
        self.cmb_resolution.currentIndexChanged.connect(self._on_resolution_changed)
        grid.addWidget(self.cmb_resolution, 3, 1)

        grid.addWidget(QLabel("Ширина (px):"), 3, 2)
        self.spn_custom_width = QSpinBox()
        self.spn_custom_width.setRange(128, 7680)
        self.spn_custom_width.setValue(1920)
        self.spn_custom_width.setEnabled(False)
        grid.addWidget(self.spn_custom_width, 3, 3)

        grid.addWidget(QLabel("Алгоритм скейлинга:"), 4, 0)
        self.cmb_scaler = QComboBox()
        self.cmb_scaler.addItems(["lanczos", "bicubic", "bilinear", "spline", "neighbor"])
        grid.addWidget(self.cmb_scaler, 4, 1)

        grid.addWidget(QLabel("Частота кадров (FPS):"), 4, 2)
        self.cmb_fps = QComboBox()
        self.cmb_fps.addItems(["Исходный", "24", "30", "60", "120"])
        grid.addWidget(self.cmb_fps, 4, 3)

        grid.addWidget(QLabel("Контроль битрейта:"), 5, 0)
        self.cmb_rate_mode = QComboBox()
        self.cmb_rate_mode.addItems([
            "Целевой размер (МБ)",
            "Постоянное качество (CRF / CQ)",
        ])
        self.cmb_rate_mode.currentIndexChanged.connect(self._on_rate_mode_changed)
        grid.addWidget(self.cmb_rate_mode, 5, 1)

        lbl_crf = QLabel("Качество (CRF/CQ):")
        lbl_crf.setToolTip("Меньше значение — выше качество (0–51)")
        grid.addWidget(lbl_crf, 5, 2)
        self.spn_crf = QSpinBox()
        self.spn_crf.setRange(0, 51)
        self.spn_crf.setValue(23)
        self.spn_crf.setToolTip("Меньше значение — выше качество (0–51)")
        self.spn_crf.valueChanged.connect(self._update_bitrate_preview)
        grid.addWidget(self.spn_crf, 5, 3)

        grid.addWidget(QLabel("Целевой размер (МБ):"), 6, 0)
        self.spn_target_mb = QDoubleSpinBox()
        self.spn_target_mb.setRange(1.0, 50000.0)
        self.spn_target_mb.setValue(20.0)
        self.spn_target_mb.setSuffix(" МБ")
        self.spn_target_mb.valueChanged.connect(self._update_bitrate_preview)
        grid.addWidget(self.spn_target_mb, 6, 1)

        grid.addWidget(QLabel("Контейнер:"), 6, 2)
        self.cmb_v_ext = QComboBox()
        self.cmb_v_ext.addItems(["mp4", "mkv", "mov", "webm", "avi"])
        grid.addWidget(self.cmb_v_ext, 6, 3)

        lay.addLayout(grid)

        self.lbl_rate_calc = QLabel("Выберите видеофайл слева для расчета битрейта.")
        self.lbl_rate_calc.setObjectName("InfoBanner")
        self.lbl_rate_calc.setWordWrap(True)
        lay.addWidget(self.lbl_rate_calc)

        lay.addStretch(1)

        btn_run_video = QPushButton("Добавить видео-рендер в очередь")
        btn_run_video.setObjectName("CyanActionBtn")
        btn_run_video.setMinimumHeight(40)
        btn_run_video.clicked.connect(self._enqueue_video_task)
        lay.addWidget(btn_run_video)

        self._on_rate_mode_changed()
        return w

    def _build_audio_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Операция:"), 0, 0)
        self.cmb_audio_op = QComboBox()
        self.cmb_audio_op.addItems([
            "Извлечь или конвертировать аудиодорожку",
            "Заменить аудиодорожку видео внешним файлом",
            "Смикшировать внешний аудиофайл со звуком видео",
        ])
        grid.addWidget(self.cmb_audio_op, 0, 1, 1, 3)

        grid.addWidget(QLabel("Формат / кодек:"), 1, 0)
        self.cmb_a_format = QComboBox()
        self.cmb_a_format.addItems(["mp3 (libmp3lame)", "aac", "flac", "wav (pcm_s16le)", "opus (libopus)"])
        grid.addWidget(self.cmb_a_format, 1, 1)

        grid.addWidget(QLabel("Битрейт:"), 1, 2)
        self.cmb_a_bitrate = QComboBox()
        self.cmb_a_bitrate.addItems(["320k", "256k", "192k", "128k", "96k", "64k"])
        grid.addWidget(self.cmb_a_bitrate, 1, 3)

        grid.addWidget(QLabel("Частота дискретизации (Гц):"), 2, 0)
        self.cmb_a_sr = QComboBox()
        self.cmb_a_sr.addItems(["48000", "44100", "32000", "22050", "16000"])
        grid.addWidget(self.cmb_a_sr, 2, 1)

        self.chk_loudnorm = QCheckBox("Нормализация громкости EBU R128 (loudnorm I=-16)")
        self.chk_loudnorm.setChecked(True)
        grid.addWidget(self.chk_loudnorm, 3, 0, 1, 4)

        self.chk_silenceremove = QCheckBox("Удаление тишины в начале и паузах (-50 dB)")
        grid.addWidget(self.chk_silenceremove, 4, 0, 1, 4)

        grid.addWidget(QLabel("Внешний аудиофайл:"), 5, 0)
        self.ed_ext_audio = QLineEdit()
        self.ed_ext_audio.setPlaceholderText("Путь к .mp3 / .wav / .flac (для замены или микширования)...")
        btn_ext_a = QPushButton("Выбрать…")
        btn_ext_a.clicked.connect(self._browse_external_audio)
        grid.addWidget(self.ed_ext_audio, 5, 1, 1, 2)
        grid.addWidget(btn_ext_a, 5, 3)

        lay.addLayout(grid)
        lay.addStretch(1)

        btn_run_audio = QPushButton("Добавить аудио-задачу в очередь")
        btn_run_audio.setObjectName("CyanActionBtn")
        btn_run_audio.setMinimumHeight(40)
        btn_run_audio.clicked.connect(self._enqueue_audio_task)
        lay.addWidget(btn_run_audio)
        return w

    def _build_special_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(10)

        grid.addWidget(QLabel("Операция:"), 0, 0)
        self.cmb_spec_op = QComboBox()
        self.cmb_spec_op.addItems([
            "Конвертация в GIF (2-проходная палитра palettegen/paletteuse)",
            "Поворот или отражение видео",
            "Стабилизация видео (FFmpeg deshake)",
            "Извлечение кадров в PNG (1 кадр/с)",
            "Склейка видео без перекодирования (Concat Demuxer)",
        ])
        grid.addWidget(self.cmb_spec_op, 0, 1, 1, 3)

        grid.addWidget(QLabel("Поворот / отражение:"), 1, 0)
        self.cmb_rotate = QComboBox()
        self.cmb_rotate.addItems([
            "90° по часовой (transpose=1)",
            "90° против часовой (transpose=2)",
            "180° (hflip,vflip)",
            "Горизонтальное зеркало (hflip)",
            "Вертикальное зеркало (vflip)",
        ])
        grid.addWidget(self.cmb_rotate, 1, 1)

        grid.addWidget(QLabel("Параметры GIF:"), 1, 2)
        self.cmb_gif_preset = QComboBox()
        for label, payload in (
            ("640 px · 15 FPS", ("640", "15")),
            ("480 px · 12 FPS", ("480", "12")),
            ("800 px · 20 FPS", ("800", "20")),
        ):
            self.cmb_gif_preset.addItem(label, payload)
        grid.addWidget(self.cmb_gif_preset, 1, 3)

        lay.addLayout(grid)

        lay.addWidget(QLabel("Файлы для склейки (Concat Demuxer):"))
        concat_row = QHBoxLayout()
        self.lst_concat = QListWidget()
        concat_btns = QVBoxLayout()
        btn_add_c = QPushButton("Добавить…")
        btn_add_c.clicked.connect(self._add_concat_files)
        btn_clr_c = QPushButton("Очистить")
        btn_clr_c.clicked.connect(self.lst_concat.clear)
        concat_btns.addWidget(btn_add_c)
        concat_btns.addWidget(btn_clr_c)
        concat_btns.addStretch(1)
        concat_row.addWidget(self.lst_concat, 1)
        concat_row.addLayout(concat_btns)
        lay.addLayout(concat_row, 1)

        btn_run_spec = QPushButton("Добавить операцию в очередь")
        btn_run_spec.setObjectName("CyanActionBtn")
        btn_run_spec.setMinimumHeight(40)
        btn_run_spec.clicked.connect(self._enqueue_special_task)
        lay.addWidget(btn_run_spec)
        return w

    def _on_user_picked_hw(self, _index: int):
        self._user_picked_hw = True

    def _on_input_editing_finished(self):
        path = self.ed_input.text().strip()
        if path and os.path.normpath(path) != os.path.normpath(self.current_file):
            self.load_file(path)

    def _on_resolution_changed(self):
        if not self.chk_stream_copy.isChecked():
            self.spn_custom_width.setEnabled(self.cmb_resolution.currentIndex() == 6)

    def _on_rate_mode_changed(self):
        if self.chk_stream_copy.isChecked():
            return
        is_target_size = (self.cmb_rate_mode.currentIndex() == 0)
        self.spn_target_mb.setEnabled(is_target_size)
        self.spn_crf.setEnabled(not is_target_size)
        self._update_bitrate_preview()

    def _on_stream_copy_toggled(self, checked: bool):
        for w in (
            self.cmb_hw_family, self.cmb_encoder, self.cmb_resolution,
            self.spn_custom_width, self.cmb_scaler, self.cmb_fps,
            self.cmb_rate_mode, self.spn_crf, self.spn_target_mb,
        ):
            w.setEnabled(not checked)
        if not checked:
            self._on_resolution_changed()
            self._on_rate_mode_changed()

    @staticmethod
    def _is_valid_timestamp(val: str) -> bool:
        val = val.strip()
        return (not val) or bool(_RE_TIMESTAMP.match(val))

    @staticmethod
    def _parse_hms_to_sec(val: str) -> float:
        val = val.strip()
        if not val or not _RE_TIMESTAMP.match(val):
            return 0.0
        parts = val.split(":")
        try:
            if len(parts) == 3:
                return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return float(parts[0]) * 60 + float(parts[1])
            return float(parts[0])
        except ValueError:
            return 0.0

    def _get_effective_duration(self) -> float:
        dur = self.media_duration
        ss_sec = self._parse_hms_to_sec(self.ed_trim_start.text())
        to_sec = self._parse_hms_to_sec(self.ed_trim_end.text())
        if to_sec > 0:
            if to_sec <= ss_sec:
                return 0.0
            return to_sec - ss_sec
        if ss_sec > 0 and dur > ss_sec:
            return dur - ss_sec
        return dur

    def _calculate_target_bitrates(self) -> tuple[int, int]:
        eff_dur = max(1.0, self._get_effective_duration())
        target_mb = self.spn_target_mb.value()
        usable_kilobits = target_mb * 8192.0 * 0.96
        total_kbps = usable_kilobits / eff_dur

        audio_kbps = 128 if total_kbps > 350 else 64
        video_kbps = max(100, int(total_kbps - audio_kbps))
        return video_kbps, audio_kbps

    def _update_bitrate_preview(self):
        if self.cmb_rate_mode.currentIndex() == 1:
            self.lbl_rate_calc.setText(
                f"Режим постоянного качества (CRF/CQ = {self.spn_crf.value()}). Размер файла зависит от сложности сцен."
            )
            return

        eff_dur = self._get_effective_duration()
        if eff_dur <= 0:
            self.lbl_rate_calc.setText(
                f"Целевой размер: {self.spn_target_mb.value():.1f} МБ. Выберите медиафайл или проверьте таймкоды обрезки."
            )
            return

        v_kbps, a_kbps = self._calculate_target_bitrates()
        self.lbl_rate_calc.setText(
            f"Расчет под {self.spn_target_mb.value():.1f} МБ (длительность {eff_dur:.1f} с): "
            f"видео {v_kbps} kbps · аудио {a_kbps} kbps"
        )

    def _update_encoder_list(self):
        fam = self.cmb_hw_family.currentData()
        self.cmb_encoder.clear()
        if fam and fam in self.gpu_encoders:
            self.cmb_encoder.addItems(self.gpu_encoders[fam])

    def _browse_input_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выбор медиафайла", "", "Media Files (*.*)")
        if path:
            self.load_file(path)

    def _browse_external_audio(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбор аудиофайла", "", "Audio Files (*.mp3 *.wav *.flac *.aac *.ogg *.m4a);;All (*.*)"
        )
        if path:
            self.ed_ext_audio.setText(os.path.normpath(path))

    def _add_concat_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Выбор видеофайлов для склейки", "", "Video Files (*.mp4 *.mkv *.mov *.avi *.webm);;All (*.*)"
        )
        for p in paths:
            self.lst_concat.addItem(os.path.normpath(p))

    def load_file(self, path: str):
        norm = os.path.normpath(path) if path else ""
        if not norm or not os.path.isfile(norm):
            return
        self.current_file = norm
        self.ed_input.setText(norm)
        self.tree_probe.clear()
        self.media_duration = 0.0
        self.lbl_summary.setText(f"Анализ файла {os.path.basename(norm)}...")

        self._probe_seq += 1
        worker = _MediaProbeWorker(self._probe_seq, norm, self)
        worker.probe_ready.connect(self._on_probe_ready)
        worker.finished.connect(worker.deleteLater)
        self._probe_worker = worker
        worker.start()

    def _on_probe_ready(self, seq_id: int, path: str, data: dict, duration: float, err_msg: str):
        if seq_id != self._probe_seq:
            return
        self.media_duration = duration
        self.tree_probe.clear()

        if data:
            fmt = data.get("format", {})
            size_mb = int(fmt.get("size", 0) or 0) / (1024 * 1024)
            bit_rate_kbps = int(fmt.get("bit_rate", 0) or 0) // 1000
            self.lbl_summary.setText(
                f"{os.path.basename(path)}  ·  {self.media_duration:.2f} с  ·  "
                f"{size_mb:.2f} МБ  ·  {bit_rate_kbps} kbps"
            )

            fmt_root = QTreeWidgetItem(self.tree_probe, ["Контейнер", fmt.get("format_long_name", "N/A")])
            QTreeWidgetItem(fmt_root, ["Длительность", f"{self.media_duration:.2f} с"])
            QTreeWidgetItem(fmt_root, ["Размер", f"{size_mb:.2f} МБ"])
            QTreeWidgetItem(fmt_root, ["Общий битрейт", f"{bit_rate_kbps} kbps"])

            for s in data.get("streams", []):
                stype = s.get("codec_type", "unknown").upper()
                idx = s.get("index", 0)
                codec = s.get("codec_name", "N/A")
                s_item = QTreeWidgetItem(self.tree_probe, [f"Поток #{idx} [{stype}]", codec])
                if stype == "VIDEO":
                    w, h = s.get("width", "?"), s.get("height", "?")
                    pix = s.get("pix_fmt", "N/A")
                    cs = s.get("color_space", "bt709")
                    fps_raw = s.get("r_frame_rate", "0/1")
                    QTreeWidgetItem(s_item, ["Разрешение", f"{w}x{h}"])
                    QTreeWidgetItem(s_item, ["Цветовое пространство", f"{pix} ({cs})"])
                    QTreeWidgetItem(s_item, ["Частота кадров", fps_raw])
                elif stype == "AUDIO":
                    sr = s.get("sample_rate", "?")
                    ch = s.get("channels", "?")
                    lang = s.get("tags", {}).get("language", "und")
                    QTreeWidgetItem(s_item, ["Дискретизация / каналы", f"{sr} Гц / {ch}"])
                    QTreeWidgetItem(s_item, ["Язык", lang])
                elif stype == "SUBTITLE":
                    lang = s.get("tags", {}).get("language", "und")
                    QTreeWidgetItem(s_item, ["Язык субтитров", lang])

            self.tree_probe.expandAll()
        elif err_msg:
            self.lbl_summary.setText(f"Ошибка анализа FFprobe: {err_msg}")
        else:
            try:
                size_mb = os.path.getsize(path) / (1024 * 1024)
            except OSError:
                size_mb = 0.0
            self.lbl_summary.setText(
                f"{os.path.basename(path)}  ·  {self.media_duration:.2f} с  ·  {size_mb:.2f} МБ"
            )

        self._update_bitrate_preview()

    def _enqueue_video_task(self):
        in_path = os.path.normpath(self.ed_input.text().strip()) if self.ed_input.text().strip() else ""
        if not in_path or not os.path.isfile(in_path):
            QMessageBox.warning(self, "Видео студия", "Выберите исходный видеофайл.")
            return

        ffmpeg_bin = resolve_tool("ffmpeg")
        if not ffmpeg_bin:
            QMessageBox.warning(self, "FFmpeg не найден", "Установите FFmpeg в окне «CLI утилиты».")
            return

        ss = self.ed_trim_start.text().strip()
        to = self.ed_trim_end.text().strip()
        if not self._is_valid_timestamp(ss) or not self._is_valid_timestamp(to):
            QMessageBox.warning(self, "Неверный таймкод", "Используйте формат ЧЧ:ММ:СС, ММ:СС или секунды.")
            return
        if to and self._parse_hms_to_sec(to) <= self._parse_hms_to_sec(ss):
            QMessageBox.warning(self, "Ошибка обрезки", "Время конца (-to) должно быть больше времени начала (-ss).")
            return

        ext = self.cmb_v_ext.currentText()
        out_path = OutputDirectoryManager.resolve_output_path(in_path, f"_obsidian.{ext}")

        cmd = [ffmpeg_bin, "-y"]
        if ss and ss != "00:00:00":
            cmd += ["-ss", ss]
        if to:
            cmd += ["-to", to]
        cmd += ["-i", in_path]

        if self.chk_stream_copy.isChecked():
            cmd += ["-c", "copy"]
            if ext in ("mp4", "mov"):
                cmd += ["-movflags", "+faststart"]
            cmd.append(out_path)
        else:
            encoder = self.cmb_encoder.currentText() or "libx264"
            audio_codec = "aac"
            if ext == "webm":
                if not any(k in encoder for k in ("vp9", "vp8", "av1")):
                    encoder = "libvpx-vp9"
                audio_codec = "libopus"

            cmd += ["-c:v", encoder]

            vf_parts = []
            res_choice = self.cmb_resolution.currentIndex()
            scaler = self.cmb_scaler.currentText()
            res_map = {1: "3840:2160", 2: "2560:1440", 3: "1920:1080", 4: "1280:720", 5: "854:480"}
            if res_choice in res_map:
                vf_parts.append(f"scale={res_map[res_choice]}:flags={scaler}")
            elif res_choice == 6:
                cw = self.spn_custom_width.value()
                vf_parts.append(f"scale={cw}:-2:flags={scaler}")

            fps_txt = self.cmb_fps.currentText()
            if fps_txt != "Исходный":
                vf_parts.append(f"fps={fps_txt}")

            if vf_parts:
                cmd += ["-vf", ",".join(vf_parts)]

            if self.cmb_rate_mode.currentIndex() == 0:
                if self._get_effective_duration() <= 0:
                    QMessageBox.warning(
                        self, "Нет данных о длительности",
                        "Дождитесь завершения анализа файла или выберите режим постоянного качества (CRF/CQ)."
                    )
                    return
                video_kbps, audio_kbps = self._calculate_target_bitrates()
                max_kbps = int(video_kbps * 1.05)
                buf_kbps = int(video_kbps * 2.0)

                if "nvenc" in encoder:
                    cmd += [
                        "-rc", "vbr",
                        "-b:v", f"{video_kbps}k",
                        "-maxrate", f"{max_kbps}k",
                        "-bufsize", f"{buf_kbps}k",
                        "-preset", "p5",
                    ]
                else:
                    cmd += [
                        "-b:v", f"{video_kbps}k",
                        "-maxrate", f"{max_kbps}k",
                        "-bufsize", f"{buf_kbps}k",
                    ]
                cmd += ["-c:a", audio_codec, "-b:a", f"{audio_kbps}k"]
            else:
                q_val = str(self.spn_crf.value())
                if "nvenc" in encoder:
                    cmd += ["-rc", "vbr", "-cq", q_val, "-b:v", "0", "-preset", "p5"]
                elif "amf" in encoder:
                    cmd += ["-rc", "cqp", "-qp_i", q_val, "-qp_p", q_val]
                elif "qsv" in encoder:
                    cmd += ["-global_quality", q_val]
                elif "vpx" in encoder:
                    cmd += ["-crf", q_val, "-b:v", "0", "-deadline", "good", "-cpu-used", "2"]
                elif "svtav1" in encoder:
                    cmd += ["-crf", q_val, "-preset", "6"]
                else:
                    cmd += ["-crf", q_val, "-preset", "medium"]
                cmd += ["-c:a", audio_codec, "-b:a", "192k" if audio_codec == "aac" else "160k"]

            if ext in ("mp4", "mov"):
                cmd += ["-movflags", "+faststart"]
            cmd.append(out_path)

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"Видео -> {os.path.basename(out_path)}",
            module_name="Видео и аудио",
            commands=[cmd],
            output_path=out_path,
            expected_duration_sec=self._get_effective_duration(),
        )
        self.engine.submit_task(spec)

    def _enqueue_audio_task(self):
        in_path = os.path.normpath(self.ed_input.text().strip()) if self.ed_input.text().strip() else ""
        if not in_path or not os.path.isfile(in_path):
            QMessageBox.warning(self, "Аудио", "Выберите исходный файл.")
            return

        ffmpeg_bin = resolve_tool("ffmpeg")
        if not ffmpeg_bin:
            QMessageBox.warning(self, "FFmpeg не найден", "Установите FFmpeg в окне «CLI утилиты».")
            return

        op_idx = self.cmb_audio_op.currentIndex()
        af_chain = []
        if self.chk_silenceremove.isChecked():
            af_chain.append("silenceremove=start_periods=1:start_silence=0.5:start_threshold=-50dB")
        if self.chk_loudnorm.isChecked():
            af_chain.append("loudnorm=I=-16:TP=-1.5:LRA=11")

        in_ext = os.path.splitext(in_path)[1].lower()
        video_out_ext = ".mkv" if in_ext in (".mkv", ".webm", ".avi") else ".mp4"

        if op_idx == 0:
            fmt_raw = self.cmb_a_format.currentText().split()[0]
            codec_map = {
                "mp3": "libmp3lame",
                "aac": "aac",
                "flac": "flac",
                "wav": "pcm_s16le",
                "opus": "libopus",
            }
            out_path = OutputDirectoryManager.resolve_output_path(in_path, f"_audio.{fmt_raw}")
            cmd = [ffmpeg_bin, "-y", "-i", in_path, "-vn"]
            if af_chain:
                cmd += ["-af", ",".join(af_chain)]
            cmd += ["-c:a", codec_map[fmt_raw]]
            if fmt_raw not in ("wav", "flac"):
                cmd += ["-b:a", self.cmb_a_bitrate.currentText()]
            cmd += ["-ar", self.cmb_a_sr.currentText(), out_path]
        elif op_idx == 1:
            ext_a = os.path.normpath(self.ed_ext_audio.text().strip()) if self.ed_ext_audio.text().strip() else ""
            if not ext_a or not os.path.isfile(ext_a):
                QMessageBox.warning(self, "Аудио", "Укажите существующий внешний аудиофайл.")
                return
            out_path = OutputDirectoryManager.resolve_output_path(in_path, f"_replaced_audio{video_out_ext}")
            cmd = [
                ffmpeg_bin, "-y", "-i", in_path, "-i", ext_a,
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest", out_path,
            ]
        else:
            ext_a = os.path.normpath(self.ed_ext_audio.text().strip()) if self.ed_ext_audio.text().strip() else ""
            if not ext_a or not os.path.isfile(ext_a):
                QMessageBox.warning(self, "Аудио", "Укажите существующий внешний аудиофайл.")
                return
            out_path = OutputDirectoryManager.resolve_output_path(in_path, f"_mixed_audio{video_out_ext}")
            cmd = [
                ffmpeg_bin, "-y", "-i", in_path, "-i", ext_a,
                "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", out_path,
            ]

        spec = TaskSpec(
            task_id=str(uuid.uuid4())[:8],
            title=f"Аудио -> {os.path.basename(out_path)}",
            module_name="Видео и аудио",
            commands=[cmd],
            output_path=out_path,
            expected_duration_sec=self.media_duration,
        )
        self.engine.submit_task(spec)

    def _enqueue_special_task(self):
        ffmpeg_bin = resolve_tool("ffmpeg")
        if not ffmpeg_bin:
            QMessageBox.warning(self, "FFmpeg не найден", "Установите FFmpeg в окне «CLI утилиты».")
            return

        op_idx = self.cmb_spec_op.currentIndex()
        task_id = str(uuid.uuid4())[:8]

        if op_idx == 4:
            if self.lst_concat.count() < 2:
                QMessageBox.warning(self, "Склейка видео", "Добавьте минимум 2 видеофайла в список.")
                return
            first_file = self.lst_concat.item(0).text()
            out_dir = OutputDirectoryManager.resolve_output_dir(first_file)
            os.makedirs(out_dir, exist_ok=True)
            list_txt = os.path.join(out_dir, f"obsidian_concat_{task_id}.txt")
            with open(list_txt, "w", encoding="utf-8") as f:
                for i in range(self.lst_concat.count()):
                    escaped = os.path.abspath(self.lst_concat.item(i).text()).replace("\\", "/").replace("'", "'\\''")
                    f.write(f"file '{escaped}'\n")
            first_stem = os.path.splitext(os.path.basename(first_file))[0]
            out_path = os.path.join(out_dir, f"{first_stem}_merged_{task_id}.mp4")
            cmd = [ffmpeg_bin, "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", out_path]

            def _cleanup_list(_ok: bool, _log: str):
                if os.path.isfile(list_txt):
                    try:
                        os.remove(list_txt)
                    except OSError:
                        pass

            spec = TaskSpec(
                task_id=task_id,
                title=f"Склейка ({self.lst_concat.count()} видео)",
                module_name="Видео и аудио",
                commands=[cmd],
                output_path=out_path,
                post_callback=_cleanup_list,
            )
            self.engine.submit_task(spec)
            return

        in_path = os.path.normpath(self.ed_input.text().strip()) if self.ed_input.text().strip() else ""
        if not in_path or not os.path.isfile(in_path):
            QMessageBox.warning(self, "Спец-операции", "Выберите исходный видеофайл слева.")
            return

        if op_idx == 0:
            w_px, fps_v = self.cmb_gif_preset.currentData() or ("640", "15")
            out_path = OutputDirectoryManager.resolve_output_path(in_path, "_palette.gif")
            filter_str = (
                f"fps={fps_v},scale={w_px}:-1:flags=lanczos,split[s0][s1];"
                f"[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer:bayer_scale=5"
            )
            cmd = [ffmpeg_bin, "-y", "-i", in_path, "-vf", filter_str, out_path]
        elif op_idx == 1:
            rot_idx = self.cmb_rotate.currentIndex()
            rot_filters = ["transpose=1", "transpose=2", "hflip,vflip", "hflip", "vflip"]
            out_path = OutputDirectoryManager.resolve_output_path(in_path, "_rotated.mp4")
            cmd = [ffmpeg_bin, "-y", "-i", in_path, "-vf", rot_filters[rot_idx], "-c:a", "copy", out_path]
        elif op_idx == 2:
            out_path = OutputDirectoryManager.resolve_output_path(in_path, "_stabilized.mp4")
            cmd = [ffmpeg_bin, "-y", "-i", in_path, "-vf", "deshake=rx=32:ry=32", "-c:a", "copy", out_path]
        else:
            frames_dir = OutputDirectoryManager.resolve_output_path(in_path, "_frames")
            os.makedirs(frames_dir, exist_ok=True)
            out_path = os.path.join(frames_dir, "frame_%05d.png")
            cmd = [ffmpeg_bin, "-y", "-i", in_path, "-vf", "fps=1", out_path]

        spec = TaskSpec(
            task_id=task_id,
            title=f"Операция -> {os.path.basename(out_path)}",
            module_name="Видео и аудио",
            commands=[cmd],
            output_path=out_path,
            expected_duration_sec=self.media_duration,
        )
        self.engine.submit_task(spec)
