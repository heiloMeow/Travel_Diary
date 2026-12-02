import json

from PySide6.QtCore import QByteArray, QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest

from .runtime import get_local_setting

DEFAULT_MODEL = "qwen3.6:latest"
MODEL_SETTING = "ai_model"
OLLAMA_UNAVAILABLE = "无法连接本机 Ollama。请安装并启动 Ollama，再到「应用设置 → 本地 AI」检测连接。"
_CHAT_URL = "http://127.0.0.1:11434/api/chat"
_MODELS_URL = "http://127.0.0.1:11434/api/tags"


def _model_name(name: str) -> str:
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def configured_model() -> str:
    name = (get_local_setting(MODEL_SETTING) or "").strip()
    return _model_name(name) if name else DEFAULT_MODEL


def _local_text_models(payload) -> list[str]:
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise ValueError("Expected Ollama model list")
    names = set()
    for model in models:
        if not isinstance(model, dict) or model.get("remote_host") or model.get("remote_model"):
            continue
        name = model.get("name") or model.get("model")
        if not isinstance(name, str) or not name.strip():
            continue
        name = _model_name(name.strip())
        base, tag = name.lower().rsplit(":", 1)
        if tag == "cloud" or tag.endswith("-cloud") or base.endswith("-cloud"):
            continue
        capabilities = model.get("capabilities")
        if isinstance(capabilities, list) and capabilities and "completion" not in capabilities:
            continue
        names.add(name)
    return sorted(names, key=str.casefold)


class OllamaClient(QObject):
    generated = Signal(str)
    models_ready = Signal(list)
    failed = Signal(str)

    def __init__(self, parent=None, *, model: str | None = None):
        super().__init__(parent)
        self._model = model or configured_model()
        self._network = QNetworkAccessManager(self)
        self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._network.finished.connect(self._finish)
        self._reply = None

    @staticmethod
    def _request(url: str, timeout_ms: int) -> QNetworkRequest:
        request = QNetworkRequest(QUrl(url))
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        request.setTransferTimeout(timeout_ms)
        return request

    def list_models(self) -> None:
        self._reply = self._network.get(self._request(_MODELS_URL, 5_000))

    def generate(self, instructions: str, content: str, output_tokens: int, response_format: dict | None = None) -> None:
        request = self._request(_CHAT_URL, 180_000)
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": content},
            ],
            "stream": False,
            "options": {"num_ctx": 8192, "num_predict": output_tokens},
        }
        family = self._model.rsplit("/", 1)[-1].split(":", 1)[0].lower()
        if family == "gpt-oss":
            payload["think"] = "low"
        elif family.startswith(("qwen3", "deepseek-r1")):
            payload["think"] = False
        if response_format is not None:
            payload["format"] = response_format
        self._reply = self._network.post(request, QByteArray(json.dumps(payload).encode("utf-8")))

    def cancel(self) -> None:
        reply, self._reply = self._reply, None
        if reply is not None:
            reply.abort()

    def _finish(self, reply: QNetworkReply) -> None:
        if reply is not self._reply:
            reply.deleteLater()
            return
        self._reply = None
        try:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if reply.operation() == QNetworkAccessManager.Operation.GetOperation:
                self._finish_model_list(reply, status)
            elif status == 404:
                self.failed.emit(f"本机 Ollama 找不到模型 {self._model}。请确认模型已安装。")
            elif reply.error() == QNetworkReply.NetworkError.ConnectionRefusedError:
                self.failed.emit("无法连接本机 Ollama。请启动 Ollama 后重试。")
            elif reply.error() in (QNetworkReply.NetworkError.TimeoutError, QNetworkReply.NetworkError.OperationCanceledError):
                self.failed.emit("本地模型响应超时，请重试。")
            elif status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
                self.failed.emit("Ollama 未能完成生成。请检查模型是否可用，然后重试。")
            else:
                self._read_result(bytes(reply.readAll()))
        finally:
            reply.deleteLater()

    def _finish_model_list(self, reply: QNetworkReply, status) -> None:
        if status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
            self.failed.emit(OLLAMA_UNAVAILABLE)
            return
        try:
            names = _local_text_models(json.loads(bytes(reply.readAll())))
        except ValueError:
            self.failed.emit("无法读取 Ollama 的模型列表。请到「应用设置 → 本地 AI」重试。")
            return
        self.models_ready.emit(names)

    def _read_result(self, body: bytes) -> None:
        try:
            response = json.loads(body)
            result = response["message"]["content"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            self.failed.emit("无法读取本地模型的回复，请重试。")
            return
        if result:
            self.generated.emit(result)
        else:
            self.failed.emit("本地模型没有返回文字，请重试。")
