import os
import sys
import re
import shlex
import subprocess
from pathlib import Path
from PyQt5 import QtCore, QtGui, QtWidgets

PYTHON_EXE = sys.executable
MAIN_SCRIPT = "open_oa_paper_tool_patched.py"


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
                universal_newlines=True,  # 文本模式
                encoding="utf-8",  # 以 UTF-8 解码子进程输出
                errors="replace",  # 少数不可解字符不致命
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


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("科研论文工具")
        self.resize(1280, 840)
        self.thread = None

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root_v = QtWidgets.QVBoxLayout(central)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        root_v.addWidget(scroll)

        container = QtWidgets.QWidget()
        scroll.setWidget(container)
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # ======= 查询与基础参数 =======
        qgroup = QtWidgets.QGroupBox("查询与基础参数")
        qgrid = QtWidgets.QGridLayout(qgroup)
        r = 0

        qgrid.addWidget(QtWidgets.QLabel("关键词（用逗号分隔）"), r, 0)
        self.queryEdit = QtWidgets.QLineEdit()
        self.queryEdit.setPlaceholderText("例如：attention module, fusion, lightweight")
        self.queryEdit.setMinimumWidth(600)
        qgrid.addWidget(self.queryEdit, r, 1, 1, 5)
        r += 1

        self.yearFrom = QtWidgets.QSpinBox()
        self.yearFrom.setRange(1900, 2100)
        self.yearFrom.setValue(2021)
        self.yearTo = QtWidgets.QSpinBox()
        self.yearTo.setRange(1900, 2100)
        self.yearTo.setValue(2025)
        self.maxSpin = QtWidgets.QSpinBox()
        self.maxSpin.setRange(1, 5000)
        self.maxSpin.setValue(120)
        self.topSpin = QtWidgets.QSpinBox()
        self.topSpin.setRange(1, 2000)
        self.topSpin.setValue(60)
        self.rateSpin = QtWidgets.QDoubleSpinBox()
        self.rateSpin.setRange(0.1, 30.0)
        self.rateSpin.setSingleStep(0.1)
        self.rateSpin.setValue(1.0)

        qgrid.addWidget(QtWidgets.QLabel("起始年份"), r, 0)
        qgrid.addWidget(self.yearFrom, r, 1)
        qgrid.addWidget(QtWidgets.QLabel("截止年份"), r, 2)
        qgrid.addWidget(self.yearTo, r, 3)
        qgrid.addWidget(QtWidgets.QLabel("每个来源最大论文数（Max）"), r, 4)
        qgrid.addWidget(self.maxSpin, r, 5)
        r += 1

        qgrid.addWidget(QtWidgets.QLabel("最多(保留)"), r, 0)
        qgrid.addWidget(self.topSpin, r, 1)
        qgrid.addWidget(QtWidgets.QLabel("间隔时间率"), r, 2)
        qgrid.addWidget(self.rateSpin, r, 3)
        r += 1



        layout.addWidget(qgroup)

        # ======= 输出设置 =======
        pathGroup = QtWidgets.QGroupBox("输出设置")
        pathLay = QtWidgets.QGridLayout(pathGroup)

        self.csvEdit = QtWidgets.QLineEdit("papers_ranked.csv")
        self.csvEdit.setMinimumWidth(500)
        btnCsv = QtWidgets.QPushButton("CSV存放位置")
        btnCsv.clicked.connect(self.choose_csv)
        pathLay.addWidget(QtWidgets.QLabel("CSV 文件"), 0, 0)
        pathLay.addWidget(self.csvEdit, 0, 1, 1, 4)
        pathLay.addWidget(btnCsv, 0, 5)

        self.pdfDirEdit = QtWidgets.QLineEdit(str(Path.cwd() / "pdfs"))
        self.pdfDirEdit.setMinimumWidth(500)
        btnPdf = QtWidgets.QPushButton("论文存放位置")
        btnPdf.clicked.connect(self.choose_pdfdir)
        pathLay.addWidget(QtWidgets.QLabel("PDF 下载文件夹"), 1, 0)
        pathLay.addWidget(self.pdfDirEdit, 1, 1, 1, 4)
        pathLay.addWidget(btnPdf, 1, 5)

        self.startSpin = QtWidgets.QSpinBox()
        self.startSpin.setRange(1, 10**9)
        self.startSpin.setValue(1)
        self.endSpin = QtWidgets.QSpinBox()
        self.endSpin.setRange(1, 10**9)
        self.endSpin.setValue(999999)
        self.overwriteCB = QtWidgets.QCheckBox("覆盖已存在（--overwrite）")
        pathLay.addWidget(QtWidgets.QLabel("下载起始 idx（start）"), 2, 0)
        pathLay.addWidget(self.startSpin, 2, 1)
        pathLay.addWidget(QtWidgets.QLabel("下载结束 idx（end）"), 2, 2)
        pathLay.addWidget(self.endSpin, 2, 3)
        pathLay.addWidget(self.overwriteCB, 2, 4)

        layout.addWidget(pathGroup)

        # ======= 按钮区 =======
        btnLayout = QtWidgets.QHBoxLayout()
        self.btnMine = QtWidgets.QPushButton("🔎 仅检索（mine）")
        self.btnOneClick = QtWidgets.QPushButton("⏬ 检索+下载（oneclick）")
        self.btnDownload = QtWidgets.QPushButton("📥 仅下载（download）")
        self.btnStop = QtWidgets.QPushButton("⛔ 停止")
        self.btnStop.setEnabled(False)
        self.btnClear = QtWidgets.QPushButton("🧹 清空日志")
        self.btnOpenCSVDir = QtWidgets.QPushButton("📂 打开 CSV 目录")
        self.btnOpenPDFDir = QtWidgets.QPushButton("📂 打开 PDF 目录")

        for b in [self.btnMine, self.btnOneClick, self.btnDownload, self.btnStop]:
            b.setMinimumWidth(150)
        btnLayout.addWidget(self.btnMine)
        btnLayout.addWidget(self.btnOneClick)
        btnLayout.addWidget(self.btnDownload)
        btnLayout.addWidget(self.btnStop)
        btnLayout.addStretch(1)
        btnLayout.addWidget(self.btnClear)
        btnLayout.addWidget(self.btnOpenCSVDir)
        btnLayout.addWidget(self.btnOpenPDFDir)
        layout.addLayout(btnLayout)

        # ======= 日志区 =======
        self.logEdit = QtWidgets.QPlainTextEdit()
        self.logEdit.setReadOnly(True)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
        font.setPointSize(10)
        self.logEdit.setFont(font)
        layout.addWidget(self.logEdit, 1)

        # 绑定
        self.btnMine.clicked.connect(self.run_mine)
        self.btnOneClick.clicked.connect(self.run_oneclick)
        self.btnDownload.clicked.connect(self.run_download)
        self.btnStop.clicked.connect(self.stop_running)
        self.btnClear.clicked.connect(lambda: self.logEdit.setPlainText(""))
        self.btnOpenCSVDir.clicked.connect(self.open_csv_dir)
        self.btnOpenPDFDir.clicked.connect(self.open_pdf_dir)

    # ---------- 辅助 ----------
    def choose_csv(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "选择/保存 CSV 文件", self.csvEdit.text(), "CSV Files (*.csv);;All Files (*)"
        )
        if path:
            self.csvEdit.setText(path)

    def choose_pdfdir(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "选择 PDF 下载文件夹", self.pdfDirEdit.text()
        )
        if path:
            self.pdfDirEdit.setText(path)

    def append_log(self, text: str):
        cursor = self.logEdit.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.insertText(text + "\n")
        self.logEdit.setTextCursor(cursor)
        self.logEdit.ensureCursorVisible()

    def set_running(self, running: bool):
        self.btnMine.setEnabled(not running)
        self.btnOneClick.setEnabled(not running)
        self.btnDownload.setEnabled(not running)
        self.btnStop.setEnabled(running)

    def ensure_main_exists(self) -> bool:
        if not Path(MAIN_SCRIPT).exists():
            self.append_log(f"[GUI-ERROR] 未找到主脚本：{MAIN_SCRIPT}")
            return False
        return True

    # === 拼接参数：只保留 must-github ===
    def build_common_args(self, subcmd: str):
        args = []
        if subcmd in ("mine", "oneclick"):
            query_text = self.queryEdit.text().strip()
            if query_text:
                parts = [p.strip() for p in re.split(r"[，,]+", query_text) if p.strip()]
                if parts:
                    args += ["--query"] + parts

            args += ["--year-from", str(self.yearFrom.value())]
            args += ["--year-to", str(self.yearTo.value())]
            args += ["--max", str(self.maxSpin.value())]
            args += ["--top", str(self.topSpin.value())]



        csv_path = self.csvEdit.text().strip() or "papers_ranked.csv"
        args += ["--csv", csv_path]

        if subcmd in ("download", "oneclick"):
            outdir = self.pdfDirEdit.text().strip()
            if outdir:
                args += ["--outdir", outdir]
            args += ["--rate", str(self.rateSpin.value())]
            if self.overwriteCB.isChecked():
                args += ["--overwrite"]

        return args

    def build_download_extra(self):
        return ["--start", str(self.startSpin.value()), "--end", str(self.endSpin.value())]

    def _run_cmd(self, subcmd: str, extra_args=None):
        if not self.ensure_main_exists():
            return
        if self.thread and self.thread.isRunning():
            self.append_log("[GUI] 已有任务在运行，请先停止或等待完成。")
            return

        cmd = [PYTHON_EXE, MAIN_SCRIPT, subcmd]
        cmd += self.build_common_args(subcmd)
        if extra_args:
            cmd += extra_args

        if subcmd in ("mine", "oneclick") and "--query" not in cmd:
            self.append_log("[GUI] 请输入关键词（用中文/英文逗号分隔），再执行。")
            return

        try:
            for i, token in enumerate(cmd):
                if token == "--csv" and i + 1 < len(cmd):
                    Path(cmd[i + 1]).parent.mkdir(parents=True, exist_ok=True)
                if token == "--outdir" and i + 1 < len(cmd):
                    Path(cmd[i + 1]).mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self.append_log(f"[GUI-ERROR] 创建输出目录失败：{e}")

        self.append_log(" ".join([shlex.quote(c) for c in cmd]))
        self.set_running(True)

        self.thread = ProcessThread(cmd_list=cmd, workdir=Path.cwd())
        self.thread.line_signal.connect(self.append_log, QtCore.Qt.QueuedConnection)
        self.thread.finished_signal.connect(self.on_finished, QtCore.Qt.QueuedConnection)
        self.thread.start()

    def on_finished(self, code: int):
        self.append_log(f"[GUI] 进程退出，返回码：{code}")
        self.set_running(False)

    def stop_running(self):
        if self.thread and self.thread.isRunning():
            self.append_log("[GUI] 正在尝试停止任务…")
            self.thread.stop()
        else:
            self.append_log("[GUI] 当前没有运行中的任务。")

    def run_mine(self):
        self._run_cmd("mine")

    def run_oneclick(self):
        self._run_cmd("oneclick")

    def run_download(self):
        self._run_cmd("download", extra_args=self.build_download_extra())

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
            self.append_log("[GUI] 下载文件夹不存在。")


def main():
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    w = MainWindow()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
