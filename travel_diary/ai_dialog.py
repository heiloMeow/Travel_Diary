from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from .ai_client import OllamaClient
from .ai_diary import JOURNEY_REVIEW, generate_from_diary
from .widgets import TaskTextEdit


class _MarkdownPreview(QTextBrowser):
    def loadResource(self, _resource_type, _name):
        return None

    def show_markdown(self, text: str) -> None:
        features = QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML
        document = self.document()
        document.setMarkdown(text, features)
        block = document.begin()
        while block.isValid():
            if block.text() and block.textList() is None:
                block_format = block.blockFormat()
                block_format.setBottomMargin(max(14, block_format.bottomMargin()))
                QTextCursor(block).setBlockFormat(block_format)
            block = block.next()


class AiResultDialog(QDialog):
    def __init__(
        self, parent, title: str, subtitle: str | None, instructions: str,
        records: Sequence[tuple[str, str]], output_tokens: int,
        *, allow_accept: bool = False, model: str | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(parent.windowIcon())
        self.resize(640, 470)
        self.setMinimumSize(420, 320)
        self._instructions = instructions
        self._is_journey_review = instructions == JOURNEY_REVIEW
        self._records = [(date, text) for date, text in records if text.strip()]
        self._output_tokens = output_tokens
        self._flow = None
        self._client = OllamaClient(self, model=model)
        self._client.generated.connect(self._advance)
        self._client.failed.connect(self._failed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        if subtitle:
            scope_label = QLabel(subtitle)
            scope_label.setTextFormat(Qt.TextFormat.PlainText)
            scope_label.setWordWrap(True)
            layout.addWidget(scope_label)

        if allow_accept:
            self._result = TaskTextEdit()
            self._result.document().setIndentWidth(16)
            self._result.setReadOnly(True)
            self._result.textChanged.connect(self._update_accept_button)
        else:
            self._result = _MarkdownPreview()
            self._result.setOpenLinks(False)
        layout.addWidget(self._result, 1)

        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        self._status.hide()
        layout.addWidget(self._status)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        actions.addStretch(1)
        self._retry = QPushButton("重新回顾" if self._is_journey_review else "重新生成")
        self._retry.setEnabled(False)
        self._retry.clicked.connect(self._start)
        actions.addWidget(self._retry)
        self._close = None
        if not self._is_journey_review:
            self._close = QPushButton("关闭")
            self._close.clicked.connect(self.reject)
            actions.addWidget(self._close)

        self._accept = None
        if allow_accept:
            self._accept = QPushButton("接受")
            self._accept.setEnabled(False)
            self._accept.clicked.connect(self.accept)
            actions.addWidget(self._accept)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

        if self._records:
            QTimer.singleShot(0, self, self._start)
        else:
            self._set_status("暂无可用于生成的文字记录。")

    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _start(self) -> None:
        if not self.isVisible():
            return
        self._flow = generate_from_diary(self._instructions, self._records, self._output_tokens)
        self._retry.setEnabled(False)
        if self._close is not None:
            self._close.setText("取消")
        if self._accept is not None:
            self._result.setReadOnly(True)
            self._accept.setEnabled(False)
        self._result.clear()
        self._advance(None)

    def _advance(self, text: str | None) -> None:
        if self._flow is None:
            return
        try:
            request = self._flow.send(text)
        except StopIteration as finished:
            self._flow = None
            if not finished.value:
                self._failed("暂无可用于生成的文字记录。")
                return
            self._retry.setEnabled(True)
            if self._close is not None:
                self._close.setText("关闭")
            if self._accept is not None:
                self._result.setReadOnly(False)
                self._result.setMarkdownText(finished.value)
                self._set_status("可以修改这份计划，接受后将保存为明日目标。")
            else:
                self._result.show_markdown(finished.value)
                self._set_status("" if self._is_journey_review else "生成完成")
        except ValueError:
            self._failed("本地模型没有返回可用的结果，请重试。")
        else:
            self._set_status("正在回顾旅程" if self._is_journey_review else request.status)
            self._client.generate(request.instructions, request.content, request.output_tokens, request.response_format)

    def _failed(self, message: str) -> None:
        self._flow = None
        self._set_status(message)
        self._retry.setEnabled(True)
        if self._close is not None:
            self._close.setText("关闭")

    def _update_accept_button(self) -> None:
        if self._accept is not None:
            self._accept.setEnabled(not self._result.isReadOnly() and bool(self.result_text()))

    def result_text(self) -> str:
        if self._accept is not None:
            return self._result.toMarkdownText().strip()
        return self._result.toPlainText().strip()

    def done(self, result: int) -> None:
        self._flow = None
        self._client.cancel()
        super().done(result)
