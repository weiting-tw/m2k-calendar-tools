#!/usr/bin/env python3
"""TOTP（RFC 6238）驗證碼產生器，只用標準函式庫，不加 pyotp 這類相依套件——
演算法本身很小（HMAC-SHA1 + 動態截斷），用 hmac/hashlib/struct/base64 十幾行就寫完，
比多拉一個套件進無人值守重拿腳本的相依樹划算。只算驗證碼，不碰任何帳密或 Cookie。"""
import base64
import hashlib
import hmac
import struct
import time


def hotp(secret: bytes, counter: int, digits: int = 6) -> str:
    """RFC 4226 HOTP：secret 是原始 bytes（不是 base32 文字），counter 是第幾個 30 秒窗。"""
    msg = struct.pack(">Q", counter)
    h = hmac.new(secret, msg, hashlib.sha1).digest()
    offset = h[-1] & 0x0F
    code = (int.from_bytes(h[offset:offset + 4], "big") & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def _b32decode(secret_b32: str) -> bytes:
    """驗證器 App 給的 base32 金鑰常常沒有補 '='（去掉空白、大小寫不拘），補齊再解。"""
    s = secret_b32.strip().replace(" ", "").upper()
    s += "=" * (-len(s) % 8)
    return base64.b32decode(s, casefold=True)


def totp(secret_b32: str, at: float = None, step: int = 30, digits: int = 6) -> str:
    """secret_b32＝驗證器 App 顯示的那串 base32 金鑰；at 省略則用目前時間。"""
    t = int(time.time() if at is None else at) // step
    return hotp(_b32decode(secret_b32), t, digits)
