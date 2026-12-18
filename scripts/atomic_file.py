#!/usr/bin/env python3
"""原地覆寫一個檔案，但留後路：寫暫存檔→保留舊檔成 .prev→改名上去；失敗可以 restore。
抽成獨立檔案（不進 auto_renew_gate_cookie.py）只是為了讓測試不必匯入 playwright。"""
import os
import shutil


def atomic_write_backup(path: str, data: bytes, mode: int = 0o600) -> None:
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())          # 斷電時別留下半個檔：passkey 模式的封存檔是唯一一份私鑰
        if os.path.exists(path):
            shutil.copy2(path, path + ".prev")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def restore_backup(path: str) -> bool:
    """有 .prev 就換回去（回 True）；沒有就什麼都不做（回 False）。"""
    prev = path + ".prev"
    if os.path.exists(prev):
        os.replace(prev, path)
        return True
    return False


def cleanup_backup(path: str) -> None:
    try:
        os.remove(path + ".prev")
    except FileNotFoundError:
        pass
