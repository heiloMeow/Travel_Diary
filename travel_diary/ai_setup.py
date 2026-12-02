from collections.abc import Callable

from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from .ai_client import DEFAULT_MODEL, OllamaClient, configured_model


class AiAvailability(QObject):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._client = OllamaClient(self)
        self._client.models_ready.connect(self._models_ready)
        self._client.failed.connect(self._unavailable)
        self._open_result: Callable[[str], None] | None = None

    def check(self, open_result: Callable[[str], None]) -> None:
        if self._open_result is None:
            self._open_result = open_result
            self._client.list_models()

    def cancel(self) -> None:
        self._open_result = None
        self._client.cancel()

    def _models_ready(self, names: list[str]) -> None:
        if self._open_result is None:
            return
        model = configured_model()
        if model not in names:
            self._unavailable(
                f"本机尚未安装所选模型 {model}。请到「应用设置 → 本地 AI」选择已安装模型或查看下载命令。"
            )
            return
        open_result, self._open_result = self._open_result, None
        if self.parent().isVisible():
            open_result(model)

    def _unavailable(self, message: str) -> None:
        if self._open_result is None:
            return
        self._open_result = None
        parent = self.parent()
        if parent.isVisible():
            QMessageBox.warning(parent, "本地 AI 暂不可用", message)


class AiSetupPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._client = OllamaClient(self)
        self._client.models_ready.connect(self._set_models)
        self._client.failed.connect(self._connection_failed)
        self._installed: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        title = QLabel("本地 AI")
        title.setStyleSheet("font-weight: 700; font-size: 14px;")
        layout.addWidget(title)

        model_row = QHBoxLayout()
        self._models = QComboBox()
        self._models.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._models.setMinimumContentsLength(12)
        model = configured_model()
        self._models.addItem(model, model)
        self._models.currentIndexChanged.connect(self._show_model_status)
        model_row.addWidget(self._models, 1)
        self._check = QPushButton("检测连接")
        self._check.clicked.connect(self.refresh)
        model_row.addWidget(self._check)
        layout.addLayout(model_row)

        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        help_row = QHBoxLayout()
        install = QPushButton("安装 Ollama…")
        install.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ollama.com/download")))
        help_row.addWidget(install)
        copy = QPushButton("复制默认模型下载命令")
        copy.setToolTip(f"下载 {DEFAULT_MODEL}，体积约 23 GB。")
        copy.clicked.connect(self._copy_download_command)
        help_row.addWidget(copy)
        help_row.addStretch(1)
        layout.addLayout(help_row)

        QTimer.singleShot(0, self, self.refresh)

    def model(self) -> str:
        return self._models.currentData() or DEFAULT_MODEL

    def refresh(self) -> None:
        if not self._check.isEnabled():
            return
        self._check.setEnabled(False)
        self._models.setEnabled(False)
        self._status.setText("正在检测本机 Ollama…")
        self._client.list_models()

    def cancel(self) -> None:
        self._client.cancel()

    def _set_models(self, names: list[str]) -> None:
        preferred = self.model()
        self._installed = names
        with QSignalBlocker(self._models):
            self._models.clear()
            if preferred not in names:
                self._models.addItem(f"{preferred}（未安装）", preferred)
            for name in names:
                self._models.addItem(name, name)
            self._models.setCurrentIndex(self._models.findData(preferred))
        self._check.setEnabled(True)
        self._models.setEnabled(bool(names))
        self._show_model_status()

    def _show_model_status(self) -> None:
        if self.model() in self._installed:
            self._status.setText("已连接 Ollama，所选模型可用。")
        elif self._installed:
            self._status.setText("已连接 Ollama。请选择已安装的模型，或下载当前所选模型。")
        else:
            self._status.setText("已连接 Ollama。下载模型后，请再点「检测连接」。")

    def _connection_failed(self, message: str) -> None:
        self._status.setText(message)
        self._check.setEnabled(True)

    def _copy_download_command(self) -> None:
        QApplication.clipboard().setText(f"ollama pull {DEFAULT_MODEL}")
        self._status.setText("已复制命令。在终端运行后，回来点「检测连接」。")
