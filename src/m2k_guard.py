"""稽核日誌與憑證失效保護：同一組帳密被上游拒絕到門檻就先擋住，別再一直送錯誤密碼（避免來源 IP 被鎖）。"""

import hashlib
import ipaddress
import os
import re
import sys
import threading
import time


# ---------- 稽核日誌與憑證失效保護 ----------
_audit_seen: dict = {}


_audit_lock = threading.Lock()      # 與憑證失敗表分開，audit 不會在持有那把鎖時被呼叫


def log_field(v, n: int = 100) -> str:
    """稽核日誌的欄位值：帳號（來自登入表單／token）與 IP（X-Forwarded-For）都是外部輸入，
    空白或換行會偽造出別的欄位，所以只留安全字元。"""
    return re.sub(r"[^\w.@+:\-]", "?", str(v))[:n]


def client_ip(xff: str, peer: str) -> str:
    """請求的真實來源 IP（/login 節流、fail2ban 日誌、401 日誌都用這個）。

    X-Forwarded-For 是用戶端可以自己帶的標頭，只有我們自己的反向代理補上去的那幾格可信：
    每層代理都把它看到的來源接在尾端，所以 M2K_TRUSTED_PROXY_HOPS=N 時取從右數第 N 格；
    設成 0 就完全不看這個標頭。沒設時沿用舊行為取最左邊一格（用戶端能自己填，換一個值就能繞過
    每個 IP 的節流），部署確定只有幾層代理後就該設。
    取到的不是合法 IP（夾帶空白或文字）、或格數比代理層數少（多半整串是偽造的）時改用連線來源，
    免得任意字串被當成 IP 寫進 fail2ban 日誌，害別人的 IP 被封。"""
    parts = [p.strip() for p in (xff or "").split(",") if p.strip()]
    hops = os.environ.get("M2K_TRUSTED_PROXY_HOPS", "").strip()
    if not parts or hops == "0":
        cand = ""
    elif hops.isdigit():
        cand = parts[-int(hops)] if len(parts) >= int(hops) else ""
    else:
        cand = parts[0]
    try:
        return str(ipaddress.ip_address(cand))
    except ValueError:
        return peer or "?"


def audit(msg: str, key=None, every: int = 60) -> None:
    """寫一行帶時間的稽核訊息到 stderr（容器日誌）。key 相同的訊息 every 秒內只寫一次，
    免得用戶端重試把日誌洗滿。刻意不寫 auth.log：那份給 fail2ban 解析。"""
    now = time.time()
    if key is not None:
        with _audit_lock:
            if now - _audit_seen.get(key, 0) < every:
                return
            if len(_audit_seen) > 2000:
                _audit_seen.clear()
            _audit_seen[key] = now
    msg = re.sub(r"[\x00-\x1f\x7f]", "?", msg)      # 帳號、IP 都是外部輸入，換行會偽造日誌行
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", file=sys.stderr, flush=True)


# 上游（Mail2000）會把「短時間多次錯誤密碼」的來源 IP 封鎖，而本 server 對上游是單一 IP：
# 一個人的應用程式專用密碼被撤銷／過期後，他的 token 在到期前（最長 30 天）每次呼叫工具
# 都會再送一次錯誤密碼，足以讓全員斷線。所以同一組憑證連續被上游 401 達門檻就暫停送出，
# 到期後只放行一次試探；成功就解除。擋在工具本體之前（server 的 _offload），不經 /login。
AUTH_FAIL_LIMIT = 2


AUTH_BLOCK_SECONDS = 900          # 與 /login 失敗節流視窗相同


_auth_fail: dict = {}             # (帳號, 密碼指紋) -> (連續失敗次數, 最後失敗時間)


_probing: set = set()             # 到期後已放行試探、還沒有結果的 key


_auth_fail_lock = threading.Lock()


def _cred_key(user, pwd):
    # 指紋只存記憶體、不寫日誌；密碼一換指紋就變，重新授權立刻解除
    return ((user or "").strip().lower(),
            hashlib.sha256((pwd or "").encode("utf-8")).hexdigest()[:16])


def cred_blocked(user, pwd, now=None) -> str:
    """這組憑證近期被上游 401 達門檻 → 回給使用者看的說明；可以送則回空字串。"""
    now = time.time() if now is None else now
    k = _cred_key(user, pwd)
    with _auth_fail_lock:
        n, last = _auth_fail.get(k, (0, 0.0))
        if n < AUTH_FAIL_LIMIT:
            return ""
        remaining = AUTH_BLOCK_SECONDS - (now - last)
        if remaining <= 0:
            # 到期：只讓這一個呼叫去試探。先在鎖內登記，並行進來的其他呼叫仍被擋；
            # 試探若沒走到 connect()（例如 others_agenda）就沒有結果，會再擋一個週期
            _auth_fail[k] = (n, now)
            _probing.add(k)
            return ""
    left = max(1, int(-(-remaining // 60)))      # 無條件進位
    audit(f"m2k-upstream-auth-blocked user={log_field(user)} resume_in={left}m", key=("blocked", user))
    return (f"mail 伺服器已連續 {n} 次拒絕這個帳號的應用程式專用密碼（可能已被撤銷或過期）。"
            f"為避免連累其他使用者（上游會封鎖本伺服器的 IP），暫停送出約 {left} 分鐘。"
            "請到 webmail 確認或重新產生應用程式專用密碼，並重新連接 connector。")


def record_auth_failure(user, pwd, via="", detail="") -> None:
    """via＝哪個協定回的 401（caldav／imap／carddav，三個共用一個計數，日誌要分得出來）；
    detail＝上游的回應文字（只有 IMAP 有：Mail2000 的拒絕措辭未知，留著日後才知道分類對不對）。"""
    now = time.time()
    k = _cred_key(user, pwd)
    with _auth_fail_lock:
        n = _auth_fail.get(k, (0, 0.0))[0] + 1     # 連續失敗：只有成功才歸零
        _auth_fail[k] = (n, now)
        _probing.discard(k)
        if len(_auth_fail) > 1000:                 # 清掉一天前的舊紀錄，記憶體不無限成長
            for old in [x for x, (_n, t) in _auth_fail.items() if now - t > 86400]:
                del _auth_fail[old]
    audit(f"m2k-upstream-auth-fail user={log_field(user)} consecutive={n}"
          + (f" via={log_field(via, 10)}" if via else "")
          + (f" detail={log_field(detail, 80)}" if detail else ""), key=("fail", user, n, via))


def record_auth_ok(user, pwd) -> None:
    k = _cred_key(user, pwd)
    with _auth_fail_lock:
        _auth_fail.pop(k, None)
        _probing.discard(k)


def release_probe(user, pwd) -> None:
    """試探沒有得到結論（逾時、403、連線錯誤——不是 401）：不該為此再擋一整個週期，
    讓下一個呼叫可以再試探。"""
    k = _cred_key(user, pwd)
    with _auth_fail_lock:
        if k in _probing:
            _probing.discard(k)
            n, _last = _auth_fail.get(k, (0, 0.0))
            _auth_fail[k] = (n, 0.0)
