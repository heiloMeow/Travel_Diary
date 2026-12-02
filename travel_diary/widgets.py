import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QMimeData, Qt, Signal, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QImage,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextListFormat,
    QTextOption,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .thumbnails import ThumbnailLoader


@dataclass
class PasteImagePayload:
    image: QImage = field(default_factory=QImage)
    display_name: str = ""
    source_path: str = ""


class TaskTextEdit(QTextEdit):
    focus_lost = Signal()
    image_pasted = Signal(object)

    _IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._auto_height_enabled = False
        self._auto_min_height = 0
        self._auto_max_height = None
        self._auto_signal_bound = False
        self._image_paste_enabled = False
        self.document().setDocumentMargin(0)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.viewport().setStyleSheet("background: transparent;")

    def enable_image_paste(self):
        self._image_paste_enabled = True

    def insertFromMimeData(self, source: QMimeData):
        if self._image_paste_enabled and source is not None:
            if source.hasUrls():
                for url in source.urls():
                    if not url.isLocalFile():
                        continue
                    path = url.toLocalFile()
                    if Path(path).suffix.lower() not in self._IMAGE_EXTS:
                        continue
                    probe = QImage(path)
                    if probe.isNull():
                        continue
                    self.image_pasted.emit(
                        PasteImagePayload(image=probe, display_name=Path(path).name, source_path=path)
                    )
                    return
            if source.hasImage():
                image = QImage(source.imageData())
                if not image.isNull():
                    self.image_pasted.emit(PasteImagePayload(image=image))
                    return
        super().insertFromMimeData(source)

    def enable_auto_height(self, min_height: int = 0, max_height: Optional[int] = None):
        self._auto_height_enabled = True
        self._auto_min_height = min_height
        self._auto_max_height = max_height
        if not self._auto_signal_bound:
            self.textChanged.connect(self.adjust_height_to_content)
            self._auto_signal_bound = True
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.adjust_height_to_content()

    def single_line_height(self) -> int:
        fm = self.fontMetrics()
        return int(fm.lineSpacing() + self.frameWidth() * 2 + 4)

    def adjust_height_to_content(self):
        if not self._auto_height_enabled:
            return

        viewport_width = max(0.0, float(self.viewport().width()))
        self.document().setTextWidth(viewport_width)
        doc_height = self.document().size().height()
        target_height = int(doc_height + self.frameWidth() * 2 + 2)
        target_height = max(target_height, self._auto_min_height)

        need_scroll = False
        if self._auto_max_height is not None:
            if target_height > self._auto_max_height:
                target_height = self._auto_max_height
                need_scroll = True

        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if need_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        if self.height() != target_height:
            self.setFixedHeight(target_height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_height_to_content()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_lost.emit()

    def _probe_format(self) -> QTextCharFormat:
        cursor = self.textCursor()
        probe = self.textCursor()
        if cursor.hasSelection():
            probe.setPosition(cursor.selectionStart() + 1)
        return probe.charFormat()

    def toggle_bold(self):
        is_bold = self._probe_format().fontWeight() >= QFont.Weight.Bold
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Weight.Normal if is_bold else QFont.Weight.Bold)
        self.mergeCurrentCharFormat(fmt)
        self.setFocus()

    def toggle_italic(self):
        is_italic = self._probe_format().fontItalic()
        fmt = QTextCharFormat()
        fmt.setFontItalic(not is_italic)
        self.mergeCurrentCharFormat(fmt)
        self.setFocus()

    def toggle_strikethrough(self):
        is_strike = self._probe_format().fontStrikeOut()
        fmt = QTextCharFormat()
        fmt.setFontStrikeOut(not is_strike)
        self.mergeCurrentCharFormat(fmt)
        self.setFocus()

    def toggle_heading(self):
        cursor = self.textCursor()
        start = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        end = cursor.selectionEnd() if cursor.hasSelection() else cursor.position()
        doc = self.document()
        start_block = doc.findBlock(start)
        end_pos = max(start, end - 1) if cursor.hasSelection() else end
        end_block = doc.findBlock(end_pos)

        blocks = []
        block = start_block
        while block.isValid():
            blocks.append(block)
            if block == end_block:
                break
            block = block.next()

        if not blocks:
            self.setFocus()
            return

        heading_level = 2
        body_size = self.document().defaultFont().pointSizeF()
        if body_size <= 0:
            body_size = self.font().pointSizeF()
        if body_size <= 0:
            body_size = 12.0
        heading_size = body_size + 3.0

        def _has_explicit_large_size(fmt: QTextCharFormat) -> bool:
            if fmt.hasProperty(QTextFormat.Property.FontPointSize):
                try:
                    if float(fmt.property(QTextFormat.Property.FontPointSize)) > body_size + 0.1:
                        return True
                except Exception:
                    pass
            if fmt.hasProperty(QTextFormat.Property.FontPixelSize):
                try:
                    if int(fmt.property(QTextFormat.Property.FontPixelSize)) > 0:
                        return True
                except Exception:
                    pass
            if fmt.hasProperty(QTextFormat.Property.FontSizeAdjustment):
                try:
                    if int(fmt.property(QTextFormat.Property.FontSizeAdjustment)) > 0:
                        return True
                except Exception:
                    pass
            return False

        def _clear_explicit_size(fmt: QTextCharFormat) -> None:
            fmt.clearProperty(QTextFormat.Property.FontPointSize)
            fmt.clearProperty(QTextFormat.Property.FontPixelSize)
            fmt.clearProperty(QTextFormat.Property.FontSizeAdjustment)

        def _is_heading_like(blk) -> bool:
            block_fmt = blk.blockFormat()
            if block_fmt.headingLevel() > 0:
                return True

            if _has_explicit_large_size(blk.charFormat()):
                return True

            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if not frag.isValid() or not frag.text().strip():
                    it += 1
                    continue
                if _has_explicit_large_size(frag.charFormat()):
                    return True
                break
            return False

        all_heading = all(_is_heading_like(blk) for blk in blocks)
        heading_on = not all_heading

        cursor.beginEditBlock()
        for blk in blocks:
            block_cursor = QTextCursor(doc)
            block_cursor.setPosition(blk.position())
            block_fmt = blk.blockFormat()
            block_fmt.setHeadingLevel(heading_level if heading_on else 0)
            block_fmt.setTopMargin(6.0 if heading_on else 0.0)
            block_fmt.setBottomMargin(4.0 if heading_on else 0.0)
            block_cursor.setBlockFormat(block_fmt)

            # Clear per-block font-size overrides so "restore to normal text" returns to
            # platform default body font instead of a hard-coded point size.
            block_char_fmt = block_cursor.blockCharFormat()
            if heading_on:
                _clear_explicit_size(block_char_fmt)
                block_char_fmt.setFontPointSize(heading_size)
                block_char_fmt.setFontWeight(QFont.Weight.Bold)
            else:
                _clear_explicit_size(block_char_fmt)
                block_char_fmt.setFontWeight(QFont.Weight.Normal)
            block_cursor.setBlockCharFormat(block_char_fmt)

            it = blk.begin()
            while not it.atEnd():
                frag = it.fragment()
                if not frag.isValid():
                    it += 1
                    continue
                frag_cursor = QTextCursor(doc)
                frag_cursor.setPosition(frag.position())
                frag_cursor.setPosition(
                    frag.position() + frag.length(),
                    QTextCursor.MoveMode.KeepAnchor,
                )
                frag_fmt = frag.charFormat()
                if heading_on:
                    _clear_explicit_size(frag_fmt)
                    frag_fmt.setFontPointSize(heading_size)
                    frag_fmt.setFontWeight(QFont.Weight.Bold)
                else:
                    _clear_explicit_size(frag_fmt)
                    frag_fmt.setFontWeight(QFont.Weight.Normal)
                frag_cursor.setCharFormat(frag_fmt)
                it += 1
        cursor.endEditBlock()

        current_fmt = self.currentCharFormat()
        if heading_on:
            _clear_explicit_size(current_fmt)
            current_fmt.setFontPointSize(heading_size)
            current_fmt.setFontWeight(QFont.Weight.Bold)
        else:
            _clear_explicit_size(current_fmt)
            current_fmt.setFontWeight(QFont.Weight.Normal)
        self.setCurrentCharFormat(current_fmt)
        self.setFocus()

    def toggle_list(self):
        cursor = self.textCursor()
        start = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        end = cursor.selectionEnd() if cursor.hasSelection() else cursor.position()
        doc = self.document()
        start_block = doc.findBlock(start)
        end_pos = max(start, end - 1) if cursor.hasSelection() else end
        end_block = doc.findBlock(end_pos)

        blocks = []
        block = start_block
        while block.isValid():
            blocks.append(block)
            if block == end_block:
                break
            block = block.next()

        if not blocks:
            self.setFocus()
            return

        all_disc_list = True
        for blk in blocks:
            text_list = blk.textList()
            if text_list is None or text_list.format().style() != QTextListFormat.Style.ListDisc:
                all_disc_list = False
                break

        cursor.beginEditBlock()
        if all_disc_list:
            # Word-like toggle: if selected paragraphs are already bullets, remove bullet list formatting.
            for blk in blocks:
                text_list = blk.textList()
                if text_list is None:
                    continue
                text_list.remove(blk)
                block_cursor = QTextCursor(doc)
                block_cursor.setPosition(blk.position())
                block_cursor.setBlockFormat(QTextBlockFormat())
        else:
            # Apply bullets paragraph-by-paragraph for the full block selection.
            list_cursor = QTextCursor(doc)
            list_cursor.setPosition(blocks[0].position())
            last_block = blocks[-1]
            list_cursor.setPosition(last_block.position() + max(0, last_block.length() - 1), QTextCursor.MoveMode.KeepAnchor)
            list_fmt = QTextListFormat()
            list_fmt.setStyle(QTextListFormat.Style.ListDisc)
            list_cursor.createList(list_fmt)
        cursor.endEditBlock()
        self.setFocus()

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_B:
                self.toggle_bold()
                return
            if event.key() == Qt.Key.Key_I:
                self.toggle_italic()
                return
        super().keyPressEvent(event)

    def toMarkdownText(self) -> str:
        return _doc_to_markdown(self.document())

    def _normalize_loaded_heading_styles(self) -> None:
        doc = self.document()
        body_size = doc.defaultFont().pointSizeF()
        if body_size <= 0:
            body_size = self.font().pointSizeF()
        if body_size <= 0:
            body_size = 12.0
        heading_size = body_size + 3.0

        block = doc.begin()
        while block.isValid():
            block_fmt = block.blockFormat()
            if block_fmt.headingLevel() > 0:
                # Normalize heading rendering across platforms after Markdown load.
                block_cursor = QTextCursor(doc)
                block_cursor.setPosition(block.position())
                patched_fmt = block_cursor.blockCharFormat()
                patched_fmt.clearProperty(QTextFormat.Property.FontPointSize)
                patched_fmt.clearProperty(QTextFormat.Property.FontPixelSize)
                patched_fmt.clearProperty(QTextFormat.Property.FontSizeAdjustment)
                patched_fmt.setFontPointSize(heading_size)
                patched_fmt.setFontWeight(QFont.Weight.Bold)
                block_cursor.setBlockCharFormat(patched_fmt)
                
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    if not frag.isValid():
                        it += 1
                        continue
                    frag_cursor = QTextCursor(doc)
                    frag_cursor.setPosition(frag.position())
                    frag_cursor.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                    frag_fmt = frag.charFormat()
                    frag_fmt.clearProperty(QTextFormat.Property.FontPointSize)
                    frag_fmt.clearProperty(QTextFormat.Property.FontPixelSize)
                    frag_fmt.clearProperty(QTextFormat.Property.FontSizeAdjustment)
                    frag_fmt.setFontPointSize(heading_size)
                    frag_fmt.setFontWeight(QFont.Weight.Bold)
                    frag_cursor.setCharFormat(frag_fmt)
                    it += 1
            block = block.next()

    def setMarkdownText(self, text: str):
        self.setMarkdown(_normalize_newlines(text) if text else '')
        if sys.platform == 'darwin':
            self._normalize_loaded_heading_styles()

def _normalize_newlines(text: str) -> str:
    return (
        text.replace('\u2029', '\n')
        .replace('\u2028', '\n')
        .replace('\r\n', '\n')
        .replace('\r', '\n')
    )


def _md_to_html(text: str) -> str:
    doc = QTextDocument()
    doc.setMarkdown(_normalize_newlines(text))
    return doc.toHtml()


def _doc_to_markdown(document) -> str:
    return _normalize_newlines(document.toMarkdown()).rstrip('\n')


class FormattedTaskTextEdit(QWidget):
    textChanged = Signal()
    focus_lost = Signal()
    image_pasted = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._edit = TaskTextEdit()
        self._edit.textChanged.connect(self.textChanged)
        self._edit.focus_lost.connect(self.focus_lost)
        layout.addWidget(self._edit)

    def enable_image_paste(self):
        self._edit.enable_image_paste()
        self._edit.image_pasted.connect(self.image_pasted)

    def toggle_bold(self):
        self._edit.toggle_bold()

    def toggle_italic(self):
        self._edit.toggle_italic()

    def toggle_strikethrough(self):
        self._edit.toggle_strikethrough()

    def toggle_heading(self):
        self._edit.toggle_heading()

    def toggle_list(self):
        self._edit.toggle_list()

    def toPlainText(self) -> str:
        return _doc_to_markdown(self._edit.document())

    def setPlainText(self, text: str):
        self._edit.setMarkdownText(text)

    def setPlaceholderText(self, text: str):
        self._edit.setPlaceholderText(text)

    def enable_auto_height(self, min_height: int = 0, max_height: Optional[int] = None):
        self._edit.enable_auto_height(min_height, max_height)


class DoubleClickLabel(QLabel):
    double_clicked = Signal()

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        self.double_clicked.emit()


class FocusLineEdit(QLineEdit):
    focus_lost = Signal()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_lost.emit()


def format_duration_ms(ms: int) -> str:
    total_seconds = max(0, int(ms / 1000))
    minutes = total_seconds // 60
    seconds = total_seconds % 60
    return f"{minutes:02d}:{seconds:02d}"


def format_countdown_seconds(seconds: int) -> str:
    total = max(0, int(seconds))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class AttachmentItemWidget(QFrame):
    IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
    AUDIO_EXTS = {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".wma"}

    def __init__(
        self,
        file_path: str,
        display_name: str,
        on_delete=None,
        allow_delete: bool = True,
        parent=None,
        path_resolver: Optional[Callable[[str, str], str]] = None,
        *,
        thumbnail_loader: ThumbnailLoader,
    ):
        super().__init__(parent)
        self.file_path = file_path
        self.display_name = display_name
        self.on_delete = on_delete
        self.allow_delete = allow_delete
        self._path_resolver = path_resolver
        self.player = None
        self.audio_output = None
        self.audio_slider = None
        self.audio_pos_label = None
        self.audio_duration = 0
        self._is_slider_dragging = False
        self._build_ui(thumbnail_loader)

    def _resolved_path(self) -> str:
        if self._path_resolver is None:
            return self.file_path
        try:
            return self._path_resolver(self.file_path, self.display_name)
        except Exception:
            return self.file_path

    def _type_suffix(self) -> str:
        if self.display_name:
            s = Path(self.display_name).suffix.lower()
            if s:
                return s
        return Path(self.file_path).suffix.lower()

    def _build_ui(self, thumbnail_loader: ThumbnailLoader):
        self.setObjectName("AttachmentItem")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        name_label = QLabel(self.display_name)
        name_label.setWordWrap(True)
        name_label.setToolTip(self.file_path)
        name_label.setStyleSheet("font-weight: 600; font-size: 12px;")
        root.addWidget(name_label)

        suffix = self._type_suffix()
        if suffix in self.IMAGE_EXTS:
            image_label = QLabel()
            image_label.setObjectName("AttachmentImagePreview")
            image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            image_label.setMinimumHeight(120)
            image_label.setMaximumHeight(180)
            root.addWidget(image_label)
            thumbnail_loader.load(self.file_path, image_label)
        elif suffix in self.AUDIO_EXTS:
            self._build_audio_controls(root)
        else:
            file_label = QLabel("文件附件")
            file_label.setStyleSheet("font-size: 12px; color: #57606a;")
            root.addWidget(file_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        actions.addStretch(1)

        open_btn = QPushButton("打开")
        open_btn.clicked.connect(self.open_file)
        actions.addWidget(open_btn)

        if self.allow_delete:
            delete_btn = QPushButton("删除")
            if callable(self.on_delete):
                delete_btn.clicked.connect(lambda _=False: self.on_delete())
            actions.addWidget(delete_btn)

        root.addLayout(actions)

    def _build_audio_controls(self, parent_layout: QVBoxLayout):
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setSource(QUrl.fromLocalFile(self._resolved_path()))

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(6)

        self.play_btn = QPushButton("播放")
        self.play_btn.clicked.connect(self.toggle_play)
        controls.addWidget(self.play_btn)

        self.audio_pos_label = QLabel("00:00/00:00")
        self.audio_pos_label.setStyleSheet("font-size: 12px; color: #57606a;")
        controls.addWidget(self.audio_pos_label)
        controls.addStretch(1)

        parent_layout.addLayout(controls)

        self.audio_slider = QSlider(Qt.Orientation.Horizontal)
        self.audio_slider.setRange(0, 0)
        self.audio_slider.sliderPressed.connect(self._on_slider_pressed)
        self.audio_slider.sliderReleased.connect(self._on_slider_released)
        parent_layout.addWidget(self.audio_slider)

        self.player.positionChanged.connect(self._on_position_changed)
        self.player.durationChanged.connect(self._on_duration_changed)
        self.player.playbackStateChanged.connect(self._on_playback_state_changed)

    def _on_slider_pressed(self):
        self._is_slider_dragging = True

    def _on_slider_released(self):
        if self.audio_slider is not None and self.player is not None:
            self.player.setPosition(self.audio_slider.value())
        self._is_slider_dragging = False

    def _on_position_changed(self, position: int):
        if self.audio_slider is not None and not self._is_slider_dragging:
            self.audio_slider.setValue(position)
        if self.audio_pos_label is not None:
            self.audio_pos_label.setText(f"{format_duration_ms(position)}/{format_duration_ms(self.audio_duration)}")

    def _on_duration_changed(self, duration: int):
        self.audio_duration = duration
        if self.audio_slider is not None:
            self.audio_slider.setRange(0, max(0, duration))
        if self.audio_pos_label is not None:
            self.audio_pos_label.setText(f"00:00/{format_duration_ms(duration)}")

    def _on_playback_state_changed(self, state):
        if self.player is None:
            return
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.play_btn.setText("暂停")
        else:
            self.play_btn.setText("播放")

    def toggle_play(self):
        if self.player is None:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def open_file(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self._resolved_path()))
