import json
import os
import socket
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from travel_diary import ai_client, runtime
from travel_diary.ai_dialog import AiResultDialog
from travel_diary.dialogs import AppSettingsDialog, HistoryDialog
from travel_diary.main_window import DiaryMainWindow
from travel_diary.storage import Database


class _OllamaStub(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self._reply({"models": self.server.models})

    def do_POST(self):
        self.server.chats.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._reply({"message": {"content": "Test reply"}})

    def _reply(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class AiSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        settings = patch.multiple(runtime, CONFIG_PATH=root / "config.json", LEGACY_CONFIG_PATH=root / "legacy.json")
        settings.start()
        self.addCleanup(settings.stop)
        self.db = Database(root / "local.db")
        self.addCleanup(self.db.close)
        self.db.save_entry_parts(self.db.get_current_date(), self.db.get_tasks()[0]["id"], "Test entry", "")
        self.window = DiaryMainWindow(self.db)
        self.window.show()
        self.addCleanup(self._dispose_window)

    def _dispose_window(self):
        self.window._detach_app_hooks()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _serve(self, models):
        server = HTTPServer(("127.0.0.1", 0), _OllamaStub)
        server.models = models
        server.chats = []
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f"http://127.0.0.1:{server.server_port}/api"
        endpoint = patch.multiple(ai_client, _MODELS_URL=f"{address}/tags", _CHAT_URL=f"{address}/chat")
        endpoint.start()
        self.addCleanup(endpoint.stop)
        return server

    def _wait_for(self, condition):
        deadline = time.monotonic() + 6
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition(), "Qt operation timed out")

    def test_settings_lists_local_chat_models_and_persists_selection(self):
        self._serve([
            {"name": "qwen3.6", "capabilities": ["completion"]},
            {"name": "gpt-oss:20b", "capabilities": ["completion", "thinking"]},
            {"name": "remote-alias", "remote_model": "some-cloud-model"},
            {"name": "qwen:cloud"},
            {"name": "embed:latest", "capabilities": ["embedding"]},
        ])
        timer = QTimer()
        chosen = []
        deadline = time.monotonic() + 6

        def pick_model():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, AppSettingsDialog):
                return
            models = dialog._ai_setup._models
            index = models.findData("gpt-oss:20b")
            if index >= 0:
                chosen.extend(models.itemData(i) for i in range(models.count()))
                models.setCurrentIndex(index)
                dialog.accept()
            elif time.monotonic() > deadline:
                dialog.reject()

        timer.timeout.connect(pick_model)
        timer.start(10)
        try:
            self.window.open_app_settings()
        finally:
            timer.stop()
        self.assertEqual(chosen, ["gpt-oss:20b", ai_client.DEFAULT_MODEL])
        self.assertEqual(runtime.get_local_setting(ai_client.MODEL_SETTING), "gpt-oss:20b")

    def test_all_three_ai_buttons_warn_when_selected_model_is_missing(self):
        server = self._serve([{"name": "a-different-model:latest"}])
        history = HistoryDialog(self.db, parent=self.window)
        history.show()
        with patch.object(QMessageBox, "warning") as warning, patch.object(AiResultDialog, "exec") as result:
            for index, button in enumerate(
                (history.daily_summary_btn, history.journey_review_btn, self.window.generate_tomorrow_btn), start=1,
            ):
                button.click()
                self._wait_for(lambda: warning.call_count == index)
                self.assertEqual(warning.call_args.args[1], "本地 AI 暂不可用")
                self.assertIn(ai_client.DEFAULT_MODEL, warning.call_args.args[2])
            result.assert_not_called()
        self.assertEqual(server.chats, [])

    def test_connection_failure_warns_and_does_not_open_generation(self):
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            endpoint = f"http://127.0.0.1:{unavailable.getsockname()[1]}/api/tags"
            with patch.object(ai_client, "_MODELS_URL", endpoint), patch.object(QMessageBox, "warning") as warning:
                with patch.object(AiResultDialog, "exec") as result:
                    self.window.generate_tomorrow_btn.click()
                    self._wait_for(lambda: warning.call_count == 1)
                    self.assertIn("请安装并启动 Ollama", warning.call_args.args[2])
                    result.assert_not_called()

    def test_available_model_is_passed_to_all_three_result_windows(self):
        model = "gpt-oss:20b"
        self._serve([{"name": model, "capabilities": ["completion"]}])
        runtime.set_local_setting(ai_client.MODEL_SETTING, model)
        history = HistoryDialog(self.db, parent=self.window)
        history.show()
        opened = []

        def capture_dialog(dialog):
            opened.append((dialog.windowTitle(), dialog._client._model))
            return QDialog.DialogCode.Rejected

        with patch.object(AiResultDialog, "exec", capture_dialog), patch.object(QMessageBox, "warning") as warning:
            for index, button in enumerate(
                (history.daily_summary_btn, history.journey_review_btn, self.window.generate_tomorrow_btn), start=1,
            ):
                button.click()
                self._wait_for(lambda: len(opened) == index)
            warning.assert_not_called()
        self.assertEqual(opened, [("总结今日", model), ("旅程回顾", model), ("生成明日计划", model)])

    def test_chat_request_uses_saved_model_and_its_thinking_mode(self):
        server = self._serve([{"name": "gpt-oss:20b"}])
        runtime.set_local_setting(ai_client.MODEL_SETTING, "gpt-oss:20b")
        client = ai_client.OllamaClient()
        replies = []
        client.generated.connect(replies.append)
        client.generate("Summarize", "Synthetic entry", 120)
        self._wait_for(lambda: bool(replies))
        self.assertEqual(replies, ["Test reply"])
        self.assertEqual(server.chats[0]["model"], "gpt-oss:20b")
        self.assertEqual(server.chats[0]["think"], "low")
