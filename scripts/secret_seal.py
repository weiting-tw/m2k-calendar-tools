#!/usr/bin/env python3
"""把無人值守重拿腳本要用的密碼／TOTP 金鑰封起來，落地檔案只存密文。
與 src/m2k_oauth.py 的 TokenCrypto 用同一種原語（AES-GCM，來自既有相依套件 cryptography），
但刻意是另一把金鑰、另一個 AAD：這份密文代表的是完整的公司帳號登入能力（密碼＋MFA），
風險遠高於 OAuth bridge token 裡的 CalDAV 應用程式專用密碼，絕不能共用金鑰——
金鑰外洩的影響範圍要跟著切開，共用金鑰等於把兩種風險綁在一起。"""
import base64
import json
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AAD = b"m2k-renew-secret-v1"


def generate_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def seal(key: bytes, payload: dict) -> bytes:
    """payload 直接進明文 JSON 再加密；回傳可落地的 bytes（nonce + 密文）。"""
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, json.dumps(payload).encode("utf-8"), _AAD)
    return nonce + ct


def unseal(key: bytes, blob: bytes) -> dict:
    """解不開（金鑰不對、檔案壞掉、被竄改）一律丟 ValueError，呼叫端據此判斷「這次不能登入」。"""
    nonce, ct = blob[:12], blob[12:]
    pt = AESGCM(key).decrypt(nonce, ct, _AAD)
    return json.loads(pt)


def key_to_text(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).decode()


def key_from_text(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.strip())


def write_private(path: str, data: bytes) -> None:
    """寫入只有自己能讀的檔案（600）。檔案已存在時 os.open 的 mode 不會生效，所以先 fchmod 再寫內容。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
