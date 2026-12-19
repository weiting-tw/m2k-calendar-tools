"""m2k 工具組共用的基礎：錯誤類別、台北時區、「跳過了什麼」的提示。

只用標準函式庫，其他模組（含重拿通行證的 sidecar 會載入的 m2kcal）都可以放心 import。
"""

import datetime as dt
import threading


TW_TZ = dt.timezone(dt.timedelta(hours=8))  # Asia/Taipei


class M2KError(Exception):
    """可預期的操作錯誤（認證/參數/找不到資源）。
    CLI 端 catch 後印出離開；MCP 端 catch 後回傳錯誤字串，避免整個 server 被殺掉。"""


AUTH_REJECTED_HINT = "請到 webmail 確認應用程式專用密碼，並重新連接 connector。"


class M2KNotFound(M2KError):
    """要的東西確定不存在（上游回 404），不是讀取失敗。刪除後的確認靠這個分辨。"""


class M2KSessionExpired(M2KError):
    """webmail session（Cookie）失效或被閘門／存取規則擋下。自動換來的 session 可以重換一次再試。
    呼叫端用類別判斷要不要重換，不看訊息文字（以前靠訊息含「過期」二字，改個措辭就會讓重換失效）。"""


class M2KNoAccount(M2KError):
    """排程端點說查無此帳號（rspCode -102 且沒有 rspMsg，實測）。只有這個才代表位址真的不存在。"""


class M2KAuthRejected(M2KError):
    """上游明確拒絕了這組帳密（HTTP 401）。呼叫端據此中止後續逐一查詢，別再多送錯誤密碼。
    訊息自帶恢復方式，呼叫端可直接回給使用者。"""


# 「跳過壞資料」的痕跡。解析失敗時繼續處理其他筆是對的（比整批失敗好），
# 但完全靜默的話，使用者看到的是「行程少了幾筆」而不是錯誤 —— 這種失敗
# 比崩潰危險，因為它看起來像正常運作。
# 用 thread-local：MCP server 把 tool 丟到 worker thread（見 _offload），
# 全域 list 會讓 A 使用者的警告混進 B 的回覆裡。
_notes = threading.local()


_NOTES_MAX = 20          # 同類錯誤通常成千上百筆，留幾則代表就夠


def clear_notes() -> None:
    _notes.items = []


def note(what: str, err: BaseException | None = None) -> None:
    """記一筆「跳過了什麼」。訊息要能讓人判斷嚴重性，不是只寫 error。"""
    items = getattr(_notes, "items", None)
    if items is None:
        items = _notes.items = []
    if len(items) >= _NOTES_MAX:
        return
    msg = what if err is None else f"{what}（{type(err).__name__}: {err}）"
    if msg not in items:
        items.append(msg)


def take_notes() -> list[str]:
    """取出並清空累積的警告。"""
    items = getattr(_notes, "items", None) or []
    _notes.items = []
    return items
