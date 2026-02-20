import os
import sys
import re
import shlex
import subprocess
from pathlib import Path
from typing import Optional

import pandas as pd
from PyQt5 import QtCore, QtGui, QtWidgets
from urllib.parse import urlparse

PYTHON_EXE = sys.executable
MAIN_SCRIPT = "open_oa_paper_tool_patched.py"


def infer_venue_from_urls(venue: str, landing_url: str, oa_url: str, source: str) -> str:
    v = (venue or "").strip()
    if v:
        return v
    url = (landing_url or oa_url or "").strip()
    if not url:
        return "unknown"
    u = urlparse(url)
    host = (u.netloc or "").lower()
    path = (u.path or "").lower()
    full = (host + path).lower()

    if "openaccess.thecvf.com" in host or host.endswith("cvf.com"):
        m = re.search(r"/(cvpr|iccv|eccv)(\d{4})", full, re.I)
        if not m:
            m = re.search(r"/(cvpr|iccv|eccv)\s*(\d{4})", full, re.I)
        if m:
            return m.group(1).upper()
        return "CVF OpenAccess"

    if "neurips.cc" in host or "papers.nips.cc" in host:
        return "NeurIPS"
    if "iclr.cc" in host:
        return "ICLR"
    if "proceedings.mlr.press" in host:
        return "PMLR"
    if "aclanthology.org" in host:
        return "ACL Anthology"
    if "aaai.org" in host:
        return "AAAI"
    if "ijcai.org" in host:
        return "IJCAI"
    if "jmlr.org" in host:
        return "JMLR"

    if "ieeexplore.ieee.org" in host:
        return "IEEE Xplore"
    if "mdpi.com" in host:
        return "MDPI"
    if "springer.com" in host:
        return "Springer"
    if "nature.com" in host:
        return "Nature"
    if "sciencedirect.com" in host:
        return "ScienceDirect"
    if "wiley.com" in host or "onlinelibrary.wiley.com" in host:
        return "Wiley"
    if "tandfonline.com" in host:
        return "Taylor & Francis"
    if "sagepub.com" in host:
        return "SAGE"
    if "acm.org" in host:
        return "ACM"

    if source == "arxiv" or "arxiv.org" in host:
        return "arXiv"

    return "unknown"


# -------------------- FlowLayout (buttons wrap) --------------------
class FlowLayout(QtWidgets.QLayout):
    def __init__(self, parent=None, margin=0, hspacing=10, vspacing=8):
        super().__init__(parent)
        self._items = []
        self._hspace = hspacing
        self._vspace = vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QtWidgets.QLayoutItem):
        self._items.append(item)

    def addWidget(self, w: QtWidgets.QWidget):
        self.addChildWidget(w)
        self.addItem(QtWidgets.QWidgetItem(w))

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return QtCore.Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QtCore.QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QtCore.QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QtCore.QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect, test_only=False):
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())

        x = effective.x()
        y = effective.y()
        line_height = 0
        right = effective.right()

        for item in self._items:
            hint = item.sizeHint()
            w = hint.width()
            h = hint.height()

            next_x = x + w + self._hspace
            if next_x - self._hspace > right and line_height > 0:
                x = effective.x()
                y = y + line_height + self._vspace
                next_x = x + w + self._hspace
                line_height = 0

            if not test_only:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))

            x = next_x
            line_height = max(line_height, h)

        total_h = (y + line_height) - rect.y() + m.bottom()
        return total_h


class ProcessThread(QtCore.QThread):
    line_signal = QtCore.pyqtSignal(str)
    finished_signal = QtCore.pyqtSignal(int)

    def __init__(self, cmd_list, workdir=None, parent=None):
        super().__init__(parent)
        self.cmd_list = cmd_list
        self.workdir = workdir
        self._proc = None
        self._stop_requested = False

    def run(self):
        try:
            self._stop_requested = False
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"

            creationflags = 0
            startupinfo = None
            if sys.platform.startswith("win"):
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

            self._proc = subprocess.Popen(
                self.cmd_list,
                cwd=self.workdir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=1,
                universal_newlines=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=creationflags,
                startupinfo=startupinfo,
            )

            for line in self._proc.stdout:
                if self._stop_requested:
                    break
                self.line_signal.emit(line.rstrip("\n"))

            if self._stop_requested and self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass

            code = self._proc.wait() if self._proc else -1

        except Exception as e:
            self.line_signal.emit(f"[GUI-ERROR] {type(e).__name__}: {e}")
            code = -1

        self.finished_signal.emit(code)

    def stop(self):
        self._stop_requested = True
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
        except Exception:
            pass


def make_app_icon() -> QtGui.QIcon:
    size = 64
    pm = QtGui.QPixmap(size, size)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing, True)

    rect = QtCore.QRectF(4, 4, size - 8, size - 8)
    p.setBrush(QtGui.QColor(35, 88, 255))
    p.setPen(QtCore.Qt.NoPen)
    p.drawRoundedRect(rect, 14, 14)

    paper = QtCore.QRectF(16, 14, 32, 40)
    p.setBrush(QtGui.QColor(255, 255, 255))
    p.drawRoundedRect(paper, 8, 8)

    pen = QtGui.QPen(QtGui.QColor(35, 88, 255))
    pen.setWidth(3)
    p.setPen(pen)
    p.drawLine(22, 26, 42, 26)
    p.drawLine(22, 34, 42, 34)
    p.drawLine(22, 42, 38, 42)

    p.setPen(QtCore.Qt.NoPen)
    p.setBrush(QtGui.QColor(255, 210, 0))
    badge = QtCore.QRectF(34, 40, 18, 14)
    p.drawRoundedRect(badge, 6, 6)
    p.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0)))
    font = QtGui.QFont()
    font.setBold(True)
    font.setPointSize(9)
    p.setFont(font)
    p.drawText(badge, QtCore.Qt.AlignCenter, "OA")
    p.end()
    return QtGui.QIcon(pm)


def mk_btn(text: str) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setCursor(QtGui.QCursor(QtCore.Qt.PointingHandCursor))
    b.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
    b.setMinimumHeight(28)
    b.setStyleSheet("""
        QPushButton {
            padding: 4px 8px;
            border: 1px solid #d0d0d0;
            border-radius: 8px;
            background: #ffffff;
            font-size: 10pt;
        }
        QPushButton:hover { background: #f3f6ff; border-color: #b8c7ff; }
        QPushButton:pressed { background: #e9efff; }
        QPushButton:disabled { color: #888; background: #f5f5f5; }
    """)
    return b


def mk_label(text: str, minw: int = 90) -> QtWidgets.QLabel:
    lab = QtWidgets.QLabel(text)
    lab.setMinimumWidth(minw)
    lab.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    return lab


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PaperTool · Open OA Paper Tool")
        self.setWindowIcon(make_app_icon())

        self.thread = None
        self.df_cache = None
        self.df_view = None

        self.toggle_not_ok = False
        self.toggle_fail_nopdf = False

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)

        root_v = QtWidgets.QVBoxLayout(central)
        root_v.setSpacing(6)
        root_v.setContentsMargins(8, 8, 8, 8)

        # 查询与基础参数
        qgroup = QtWidgets.QGroupBox("查询与基础参数")
        qgrid = QtWidgets.QGridLayout(qgroup)
        qgrid.setContentsMargins(10, 8, 10, 8)
        qgrid.setHorizontalSpacing(10)
        qgrid.setVerticalSpacing(8)
        qgrid.setColumnMinimumWidth(0, 170)
        qgrid.setColumnStretch(1, 1)

        self.queryEdit = QtWidgets.QLineEdit()
        self.queryEdit.setPlaceholderText("例如：skeleton-based action recognition, LLMs")

        self.yearFrom = QtWidgets.QSpinBox()
        self.yearFrom.setRange(1900, 2100)
        self.yearFrom.setValue(2021)

        self.yearTo = QtWidgets.QSpinBox()
        self.yearTo.setRange(1900, 2100)
        self.yearTo.setValue(2026)

        self.maxSpin = QtWidgets.QSpinBox()
        self.maxSpin.setRange(1, 5000)
        self.maxSpin.setValue(999)

        self.topSpin = QtWidgets.QSpinBox()
        self.topSpin.setRange(1, 5000)
        self.topSpin.setValue(999)

        self.rateSpin = QtWidgets.QDoubleSpinBox()
        self.rateSpin.setRange(0.1, 30.0)
        self.rateSpin.setSingleStep(0.1)
        self.rateSpin.setValue(1.0)

        # 让年份框更紧凑
        self.yearFrom.setFixedWidth(90)
        self.yearTo.setFixedWidth(90)

        # 让 max/top 更紧凑（可选）
        self.maxSpin.setFixedWidth(90)
        self.topSpin.setFixedWidth(90)

        # 下载间隔更紧凑
        self.rateSpin.setFixedWidth(90)

        qgrid.addWidget(mk_label("关键词（用逗号分隔）", 170), 0, 0)
        qgrid.addWidget(self.queryEdit, 0, 1, 1, 7)

        qgrid.addWidget(mk_label("起始年份", 90), 1, 0)
        qgrid.addWidget(self.yearFrom, 1, 1)

        qgrid.addWidget(mk_label("截止年份", 90), 1, 2)
        qgrid.addWidget(self.yearTo, 1, 3)

        qgrid.addWidget(mk_label("最大搜索数量", 52), 1, 4)
        qgrid.addWidget(self.maxSpin, 1, 5)

        qgrid.addWidget(mk_label("最多保留数量", 52), 1, 6)
        qgrid.addWidget(self.topSpin, 1, 7)

        # ✅ 新增：下载间隔放在同一行 topSpin 后面
        qgrid.addWidget(mk_label("下载间隔", 70), 1, 8)
        qgrid.addWidget(self.rateSpin, 1, 9)

        # 搜索模式选择
        mode_group = QtWidgets.QGroupBox("搜索模式")
        mode_layout = QtWidgets.QHBoxLayout(mode_group)
        self.modeOA = QtWidgets.QRadioButton("OA论文（OpenAlex + arXiv）")
        self.modeOA.setChecked(True)
        self.modeNonOA = QtWidgets.QRadioButton("非OA出版商（CrossRef + Semantic Scholar）")
        mode_layout.addWidget(self.modeOA)
        mode_layout.addWidget(self.modeNonOA)
        mode_layout.addStretch(1)
        
        # 出版商筛选（仅非OA模式使用）
        self.publisherFilter = QtWidgets.QLineEdit()
        self.publisherFilter.setPlaceholderText("指定出版商（如：Elsevier Springer IEEE），留空搜索所有")
        self.publisherFilter.setEnabled(False)
        mode_layout.addWidget(QtWidgets.QLabel("出版商筛选:"))
        mode_layout.addWidget(self.publisherFilter, 1)
        
        self.modeNonOA.toggled.connect(self.publisherFilter.setEnabled)
        
        qgrid.addWidget(mode_group, 3, 0, 1, 8)

        root_v.addWidget(qgroup)

        # 输出设置
        pathGroup = QtWidgets.QGroupBox("输出设置")
        pathLay = QtWidgets.QGridLayout(pathGroup)
        pathLay.setContentsMargins(10, 8, 10, 8)
        pathLay.setHorizontalSpacing(10)
        pathLay.setVerticalSpacing(8)
        pathLay.setColumnMinimumWidth(0, 170)
        pathLay.setColumnStretch(1, 1)

        self.csvEdit = QtWidgets.QLineEdit("papers_ranked.csv")
        self.pdfDirEdit = QtWidgets.QLineEdit(str(Path.cwd() / "pdfs"))

        btnCsv = mk_btn("选择 CSV")
        btnPdf = mk_btn("选择 PDF 目录")

        self.startSpin = QtWidgets.QSpinBox()
        self.startSpin.setRange(1, 10**9)
        self.startSpin.setValue(1)

        self.endSpin = QtWidgets.QSpinBox()
        self.endSpin.setRange(1, 10**9)
        self.endSpin.setValue(999999)

        self.overwriteCB = QtWidgets.QCheckBox("覆盖已存在（--overwrite）")
        self.retryFailedCB = QtWidgets.QCheckBox("仅重试失败（--retry-failed）")

        pathLay.addWidget(mk_label("CSV 文件", 170), 0, 0)
        pathLay.addWidget(self.csvEdit, 0, 1, 1, 5)
        pathLay.addWidget(btnCsv, 0, 6)

        pathLay.addWidget(mk_label("PDF 下载目录", 170), 1, 0)
        pathLay.addWidget(self.pdfDirEdit, 1, 1, 1, 5)
        pathLay.addWidget(btnPdf, 1, 6)

        pathLay.addWidget(mk_label("start", 170), 2, 0)
        pathLay.addWidget(self.startSpin, 2, 1)
        pathLay.addWidget(QtWidgets.QLabel("end"), 2, 2)
        pathLay.addWidget(self.endSpin, 2, 3)
        pathLay.addWidget(self.overwriteCB, 2, 4)
        pathLay.addWidget(self.retryFailedCB, 2, 5)

        root_v.addWidget(pathGroup)

        btnCsv.clicked.connect(self.choose_csv)
        btnPdf.clicked.connect(self.choose_pdfdir)

        # 操作按钮
        btnGroup = QtWidgets.QGroupBox("操作")
        btnGroupLay = QtWidgets.QVBoxLayout(btnGroup)
        btnGroupLay.setContentsMargins(10, 8, 10, 8)

        flow_widget = QtWidgets.QWidget()
        flow_widget.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)

        self.flow = FlowLayout(flow_widget, margin=0, hspacing=10, vspacing=8)
        flow_widget.setLayout(self.flow)

        self.btnMine = mk_btn("🔎 仅检索（mine）")
        self.btnOneClick = mk_btn("⏬ 检索+下载（oneclick）")
        self.btnDownload = mk_btn("📥 范围下载（download）")
        self.btnLoadPreview = mk_btn("🔄 刷新预览")
        self.btnStop = mk_btn("⛔ 停止")
        self.btnStop.setEnabled(False)

        self.btnClear = mk_btn("🧹 清空日志")
        self.btnOpenCSVDir = mk_btn("📂 打开 CSV 目录")
        self.btnOpenPDFDir = mk_btn("📂 打开 PDF 目录")

        for b in [
            self.btnMine, self.btnOneClick, self.btnDownload, self.btnLoadPreview,
            self.btnStop, self.btnClear, self.btnOpenCSVDir, self.btnOpenPDFDir
        ]:
            self.flow.addWidget(b)

        btnGroupLay.addWidget(flow_widget)
        root_v.addWidget(btnGroup)

        # 预览 + 日志
        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.splitter.setChildrenCollapsible(False)

        previewGroup = QtWidgets.QGroupBox("CSV 预览（可勾选 / 右键菜单 / 双击打开网页）")
        previewLay = QtWidgets.QVBoxLayout(previewGroup)
        previewLay.setContentsMargins(10, 8, 10, 8)
        previewLay.setSpacing(6)

        filterRow = QtWidgets.QHBoxLayout()
        filterRow.setSpacing(8)
        filterRow.addWidget(QtWidgets.QLabel("过滤（标题/venue/状态/原因）:"))
        self.filterEdit = QtWidgets.QLineEdit()
        self.filterEdit.setPlaceholderText("输入关键字过滤（不区分大小写）")
        self.filterEdit.textChanged.connect(self.apply_filter)
        filterRow.addWidget(self.filterEdit, 1)

        self.previewLimitSpin = QtWidgets.QSpinBox()
        self.previewLimitSpin.setRange(10, 5000)
        self.previewLimitSpin.setValue(200)
        filterRow.addWidget(QtWidgets.QLabel("预览行数"))
        filterRow.addWidget(self.previewLimitSpin)
        previewLay.addLayout(filterRow)

        self.table = QtWidgets.QTableWidget()
        self.table.setColumnCount(12)
        self.table.setHorizontalHeaderLabels([
            "rank", "year", "venue", "title", "is_oa", "has_code",
            "download_status", "download_reason", "pdf_path",
            "publisher", "access_type", "journal_name"
        ])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        previewLay.addWidget(self.table, 1)

        logGroup = QtWidgets.QGroupBox("运行日志")
        logLay = QtWidgets.QVBoxLayout(logGroup)
        logLay.setContentsMargins(10, 8, 10, 8)

        self.logEdit = QtWidgets.QPlainTextEdit()
        self.logEdit.setReadOnly(True)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        font.setPointSize(10)
        self.logEdit.setFont(font)
        logLay.addWidget(self.logEdit, 1)

        self.splitter.addWidget(previewGroup)
        self.splitter.addWidget(logGroup)
        self.splitter.setSizes([720, 160])
        root_v.addWidget(self.splitter, 1)

        # bind
        self.btnMine.clicked.connect(self.run_mine)
        self.btnOneClick.clicked.connect(self.run_oneclick)
        self.btnDownload.clicked.connect(self.run_download_range)
        self.btnLoadPreview.clicked.connect(self.load_preview)
        self.btnStop.clicked.connect(self.stop_running)
        self.btnClear.clicked.connect(lambda: self.logEdit.setPlainText(""))
        self.btnOpenCSVDir.clicked.connect(self.open_csv_dir)
        self.btnOpenPDFDir.clicked.connect(self.open_pdf_dir)

        QtCore.QTimer.singleShot(250, self.load_preview)

    def append_log(self, text: str):
        cursor = self.logEdit.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.insertText(text + "\n")
        self.logEdit.setTextCursor(cursor)
        self.logEdit.ensureCursorVisible()

    def set_running(self, running: bool):
        for b in [self.btnMine, self.btnOneClick, self.btnDownload, self.btnLoadPreview,
                  self.btnClear, self.btnOpenCSVDir, self.btnOpenPDFDir]:
            b.setEnabled(not running)
        self.btnStop.setEnabled(running)

    def choose_csv(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "选择 CSV 文件", self.csvEdit.text(), "CSV Files (*.csv);;All Files (*)"
        )
        if path:
            self.csvEdit.setText(path)
            self.load_preview()

    def choose_pdfdir(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择 PDF 下载目录", self.pdfDirEdit.text()
        )
        if path:
            self.pdfDirEdit.setText(path)

    def ensure_main_exists(self) -> bool:
        if not Path(MAIN_SCRIPT).exists():
            self.append_log(f"[GUI-ERROR] 未找到主脚本：{MAIN_SCRIPT}")
            return False
        return True

    def build_query_args(self):
        args = []
        query_text = self.queryEdit.text().strip()
        if query_text:
            parts = [p.strip() for p in re.split(r"[，,]+", query_text) if p.strip()]
            if parts:
                args += ["--query"] + parts
        args += ["--year-from", str(self.yearFrom.value())]
        args += ["--year-to", str(self.yearTo.value())]
        args += ["--max", str(self.maxSpin.value())]
        args += ["--top", str(self.topSpin.value())]
        
        # 非OA搜索模式
        if self.modeNonOA.isChecked():
            args += ["--non-oa"]
            pub_filter = self.publisherFilter.text().strip()
            if pub_filter:
                pubs = [p.strip() for p in re.split(r"[，,\s]+", pub_filter) if p.strip()]
                args += ["--publishers"] + pubs
        
        return args

    def build_download_common_args(self):
        args = []
        csv_path = self.csvEdit.text().strip() or "papers_ranked.csv"
        outdir = self.pdfDirEdit.text().strip() or str(Path.cwd() / "pdfs")
        args += ["--csv", csv_path, "--outdir", outdir, "--rate", str(self.rateSpin.value())]
        if self.overwriteCB.isChecked():
            args += ["--overwrite"]
        if self.retryFailedCB.isChecked():
            args += ["--retry-failed"]
        return args

    def _run_cmd(self, subcmd: str, extra_args=None):
        if not self.ensure_main_exists():
            return
        if self.thread and self.thread.isRunning():
            self.append_log("[GUI] 已有任务在运行，请先停止或等待完成。")
            return

        cmd = [PYTHON_EXE, MAIN_SCRIPT, subcmd]
        if extra_args:
            cmd += extra_args

        self.append_log(" ".join([shlex.quote(c) for c in cmd]))
        self.set_running(True)

        self.thread = ProcessThread(cmd_list=cmd, workdir=Path.cwd())
        self.thread.line_signal.connect(self.append_log, QtCore.Qt.QueuedConnection)
        self.thread.finished_signal.connect(self.on_finished, QtCore.Qt.QueuedConnection)
        self.thread.start()

    def on_finished(self, code: int):
        self.append_log(f"[GUI] 进程退出，返回码：{code}")
        self.set_running(False)
        self.load_preview()

    def stop_running(self):
        if self.thread and self.thread.isRunning():
            self.append_log("[GUI] 正在尝试停止任务…")
            self.thread.stop()
        else:
            self.append_log("[GUI] 当前没有运行中的任务。")

    def run_mine(self):
        qargs = self.build_query_args()
        if "--query" not in qargs:
            self.append_log("[GUI] 请输入关键词再执行 mine。")
            return
        csv_path = self.csvEdit.text().strip() or "papers_ranked.csv"
        cmd_args = qargs + ["--csv", csv_path]
        self._run_cmd("mine", cmd_args)

    def run_oneclick(self):
        qargs = self.build_query_args()
        if "--query" not in qargs:
            self.append_log("[GUI] 请输入关键词再执行 oneclick。")
            return
        cmd_args = qargs + self.build_download_common_args()
        cmd_args += ["--start", str(self.startSpin.value()), "--end", str(self.endSpin.value())]
        self._run_cmd("oneclick", cmd_args)

    def run_download_range(self):
        cmd_args = self.build_download_common_args()
        cmd_args += ["--start", str(self.startSpin.value()), "--end", str(self.endSpin.value())]
        self._run_cmd("download", cmd_args)

    def load_preview(self):
        csv_path = Path(self.csvEdit.text().strip() or "papers_ranked.csv")
        if not csv_path.exists():
            self.table.setRowCount(0)
            self.df_cache = None
            self.df_view = None
            return

        try:
            df = pd.read_csv(str(csv_path), keep_default_na=False)
        except Exception as e:
            self.append_log(f"[GUI-ERROR] 读取 CSV 失败：{e}")
            self.df_cache = None
            self.df_view = None
            self.table.setRowCount(0)
            return

        for col in ["venue", "landing_url", "oa_url", "source", "pdf_path", "download_status", "download_reason",
                    "publisher", "access_type", "journal_name", "publisher_category", "volume", "issue", "pages"]:
            if col not in df.columns:
                df[col] = ""

        # ✅ 兜底补全 venue：旧 CSV 也能显示会议/期刊/出版平台
        def _fill_venue(row):
            return infer_venue_from_urls(
                str(row.get("venue", "") or ""),
                str(row.get("landing_url", "") or ""),
                str(row.get("oa_url", "") or ""),
                str(row.get("source", "") or "")
            )

        df["venue"] = df.apply(_fill_venue, axis=1)

        self.df_cache = df
        self.apply_filter()

    def apply_filter(self):
        if self.df_cache is None:
            return
        df = self.df_cache.copy()
        key = self.filterEdit.text().strip().lower()
        if key:
            def _hit(row):
                t = str(row.get("title", "")).lower()
                v = str(row.get("venue", "")).lower()
                s = str(row.get("download_status", "")).lower()
                r = str(row.get("download_reason", "")).lower()
                p = str(row.get("publisher", "")).lower()
                a = str(row.get("access_type", "")).lower()
                j = str(row.get("journal_name", "")).lower()
                return (key in t) or (key in v) or (key in s) or (key in r) or (key in p) or (key in a) or (key in j)
            df = df[df.apply(_hit, axis=1)]

        limit = int(self.previewLimitSpin.value())
        df = df.head(limit)
        self.df_view = df.reset_index(drop=True)
        self.populate_table(self.df_view)

    def _make_center_item(self, text: str) -> QtWidgets.QTableWidgetItem:
        it = QtWidgets.QTableWidgetItem(str(text))
        it.setTextAlignment(QtCore.Qt.AlignCenter)
        return it

    def populate_table(self, df_view):
        self.table.setRowCount(0)
        self.table.setRowCount(len(df_view))

        self.table.setColumnWidth(0, 70)   # rank
        self.table.setColumnWidth(1, 70)   # year
        self.table.setColumnWidth(2, 200)  # venue
        self.table.setColumnWidth(3, 500)  # title
        self.table.setColumnWidth(4, 60)   # is_oa
        self.table.setColumnWidth(5, 80)   # has_code
        self.table.setColumnWidth(6, 120)  # download_status
        self.table.setColumnWidth(7, 150)  # download_reason
        self.table.setColumnWidth(8, 300)  # pdf_path
        self.table.setColumnWidth(9, 100)  # publisher
        self.table.setColumnWidth(10, 90)  # access_type
        self.table.setColumnWidth(11, 150) # journal_name

        for row_i in range(len(df_view)):
            row = df_view.iloc[row_i]
            self.table.setItem(row_i, 0, self._make_center_item(row.get("rank", "")))
            self.table.setItem(row_i, 1, self._make_center_item(row.get("year", "")))
            self.table.setItem(row_i, 2, self._make_center_item(row.get("venue", "")))
            self.table.setItem(row_i, 3, self._make_center_item(row.get("title", "")))
            self.table.setItem(row_i, 4, self._make_center_item(row.get("is_oa", "")))
            self.table.setItem(row_i, 5, self._make_center_item(row.get("has_code", "")))
            self.table.setItem(row_i, 6, self._make_center_item(row.get("download_status", "")))
            self.table.setItem(row_i, 7, self._make_center_item(row.get("download_reason", "")))
            self.table.setItem(row_i, 8, self._make_center_item(row.get("pdf_path", "")))
            self.table.setItem(row_i, 9, self._make_center_item(row.get("publisher", "")))
            self.table.setItem(row_i, 10, self._make_center_item(row.get("access_type", "")))
            self.table.setItem(row_i, 11, self._make_center_item(row.get("journal_name", row.get("venue", ""))))

        self.table.resizeRowsToContents()

    def open_csv_dir(self):
        csv_path = Path(self.csvEdit.text().strip() or "papers_ranked.csv")
        if csv_path.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(csv_path.parent.resolve())))
        else:
            self.append_log("[GUI] CSV 尚未生成或路径不存在。")

    def open_pdf_dir(self):
        outdir = Path(self.pdfDirEdit.text().strip() or (Path.cwd() / "pdfs"))
        if outdir.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(outdir.resolve())))
        else:
            self.append_log("[GUI] PDF 目录不存在。")


def main():
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)

    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")

    w = MainWindow()
    w.showMaximized()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
