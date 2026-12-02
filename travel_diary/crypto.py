import os
import secrets
import shutil
import tempfile
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

MAGIC = b"TDA1"
MAGIC_LEN = len(MAGIC)
SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
KDF_ITERATIONS = 100_000
KEY_LEN = 32

TEMP_DIR_PREFIX = "td_dec_"


class InvalidEncryptedFileError(Exception):
    pass


def derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_LEN,
        salt=salt,
        iterations=KDF_ITERATIONS,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_file(src: Path, dst: Path, passphrase: str) -> None:
    src = Path(src)
    dst = Path(dst)
    salt = secrets.token_bytes(SALT_LEN)
    nonce = secrets.token_bytes(NONCE_LEN)
    key = derive_key(passphrase, salt)
    plaintext = src.read_bytes()
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("wb") as f:
        f.write(MAGIC)
        f.write(salt)
        f.write(nonce)
        f.write(ciphertext)


def _read_encrypted_data(src: Path) -> tuple[bytes, bytes, bytes]:
    with Path(src).open("rb") as f:
        magic = f.read(MAGIC_LEN)
        if magic != MAGIC:
            raise InvalidEncryptedFileError(f"unrecognized magic: {magic!r}")
        salt = f.read(SALT_LEN)
        nonce = f.read(NONCE_LEN)
        ciphertext = f.read()
    if len(salt) != SALT_LEN or len(nonce) != NONCE_LEN:
        raise InvalidEncryptedFileError("truncated header")
    return salt, nonce, ciphertext


def decrypt_file(src: Path, dst: Path, passphrase: str) -> None:
    salt, nonce, ciphertext = _read_encrypted_data(src)
    key = derive_key(passphrase, salt)
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(plaintext)


def is_encrypted_file(path: Path) -> bool:
    try:
        with Path(path).open("rb") as f:
            head = f.read(MAGIC_LEN)
    except OSError:
        return False
    return head == MAGIC


def read_enc_header(path: Path) -> Optional[bytes]:
    """Return the first MAGIC + SALT + NONCE bytes (32 bytes) if path is a
    TDA1-encrypted file; return None otherwise (non-encrypted, truncated, or
    unreadable). Useful as a cheap content fingerprint — same plaintext
    encrypted under different keys will have different salt + nonce, so the
    32-byte prefix differs even though file size is identical."""
    header_len = MAGIC_LEN + SALT_LEN + NONCE_LEN
    try:
        with Path(path).open("rb") as f:
            data = f.read(header_len)
    except OSError:
        return None
    if len(data) < header_len:
        return None
    if data[:MAGIC_LEN] != MAGIC:
        return None
    return data


def _decrypt_with_passphrases(src: Path, passphrases) -> tuple[bytes, str]:
    last_exc = None
    salt, nonce, ciphertext = _read_encrypted_data(src)
    for passphrase in filter(None, passphrases):
        try:
            key = derive_key(passphrase, salt)
            return AESGCM(key).decrypt(nonce, ciphertext, None), passphrase
        except InvalidTag as exc:
            last_exc = exc
    raise InvalidEncryptedFileError("no passphrase worked") from last_exc


def decrypt_attachment_bytes(src: Path, passphrases) -> bytes:
    plaintext, _ = _decrypt_with_passphrases(src, passphrases)
    return plaintext


def decrypt_file_with_fallback(src: Path, dst: Path, passphrases) -> str:
    plaintext, passphrase = _decrypt_with_passphrases(src, passphrases)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(plaintext)
    return passphrase


class DecryptedTempCache:
    def __init__(self, passphrases):
        if isinstance(passphrases, str):
            passphrases = [passphrases]
        self._passphrases = [p for p in (passphrases or []) if p]
        self._root: Optional[Path] = None
        self._entries: Dict[str, Tuple[Path, float]] = {}

    def set_passphrases(self, passphrases) -> None:
        if isinstance(passphrases, str):
            passphrases = [passphrases]
        self._passphrases = [p for p in (passphrases or []) if p]
        # 旧 cache 里的临时文件可能是用旧 passphrase 解出来的；passphrase 变了
        # 之后这些缓存仍然是相同明文（同一加密文件），但为了避免任何错配，
        # 直接清空让下次访问重新走 fallback 解密。
        self._purge_entries()

    def _purge_entries(self) -> None:
        for path, _ in self._entries.values():
            try:
                path.unlink()
            except OSError:
                pass
        self._entries.clear()

    def _ensure_root(self) -> Path:
        if self._root is None or not self._root.exists():
            self._root = Path(tempfile.mkdtemp(prefix=TEMP_DIR_PREFIX))
        return self._root

    def get_or_decrypt(self, encrypted_path: Path, display_name: str) -> Path:
        enc = Path(encrypted_path)
        key = str(enc.resolve())
        try:
            mtime = enc.stat().st_mtime
        except OSError as exc:
            raise FileNotFoundError(f"encrypted attachment missing: {enc}") from exc

        cached = self._entries.get(key)
        if cached is not None:
            cached_path, cached_mtime = cached
            if cached_mtime == mtime and cached_path.exists():
                return cached_path
            try:
                cached_path.unlink()
            except OSError:
                pass

        root = self._ensure_root()
        sub = Path(tempfile.mkdtemp(prefix="att_", dir=root))
        safe_name = self._safe_temp_name(display_name, enc)
        out = sub / safe_name
        decrypt_file_with_fallback(enc, out, self._passphrases)
        self._entries[key] = (out, mtime)
        return out

    @staticmethod
    def _safe_temp_name(display_name: str, encrypted_path: Path) -> str:
        display = (display_name or "").strip()
        if display:
            base = Path(display).name
            if base:
                return base
        stem = encrypted_path.name
        if stem.endswith(".enc"):
            stem = stem[: -len(".enc")]
        return stem or "attachment"

    def cleanup(self) -> None:
        if self._root is not None and self._root.exists():
            shutil.rmtree(self._root, ignore_errors=True)
        self._root = None
        self._entries.clear()

    @staticmethod
    def cleanup_stale_dirs(max_age_seconds: float = 7 * 24 * 3600) -> int:
        tmp = Path(tempfile.gettempdir())
        removed = 0
        now = time.time()
        try:
            children = list(tmp.iterdir())
        except OSError:
            return 0
        for child in children:
            if not child.is_dir() or not child.name.startswith(TEMP_DIR_PREFIX):
                continue
            try:
                age = now - child.stat().st_mtime
            except OSError:
                continue
            if age < max_age_seconds:
                continue
            shutil.rmtree(child, ignore_errors=True)
            removed += 1
        return removed
