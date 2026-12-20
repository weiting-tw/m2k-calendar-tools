"""webmail（Mail2000 網頁版）那一側：SSO 閘門 cookie、用帳密換 session、排程端點（查他人行程）、
公用行事曆（會議室、公務車、設備）。CalDAV 那一側留在 m2kcal。

測試要換掉網路呼叫時，換這個模組的 _sched_get／_feeds_get（fetch_schedule 等函式在這裡呼叫它們）。
"""

import datetime as dt
import hashlib
import os
import re
import threading
import time
from m2k_core import M2KError, M2KNoAccount, M2KSessionExpired, TW_TZ, note
from m2k_guard import _cred_key, audit, record_auth_failure, record_auth_ok, release_probe
from m2k_render import _WK


# ---------- 他人行事曆：webmail 排程端點（需 webmail Cookie） ----------
# /cgi-bin/cal/calsrv/schedule/{email}/instances 是原生「會議排程」頁查與會者用的端點：
# 對全公司任何人都回完整事件（不必對方分享），但只吃 webmail 登入 cookie，
# 拿 CalDAV 的 Basic 認證直打會被 nginx 回 410。登入是 SAML，程式換不到 cookie，
# 只能由使用者從已登入的瀏覽器複製過來、client 端持有，伺服器用完即丟（見 docs/adr/0002）。
# 2026-09 實測 13 個 cookie 裡只有 `key` 是必要的。2026-12 起 mail 前面多了 oauth2-proxy SSO 閘門
# （沒帶閘門 cookie 一律 302 → /oauth2/start），已登入瀏覽器的請求除了 `key` 還帶
# `_oauth2_proxy_0`／`_oauth2_proxy_1`（大 cookie 分段），所以要複製整串、不能只抄 key。
# Cookie 字串由程式原樣送出，不做裁剪；其餘 dt*/rx* 之類的追蹤 cookie 帶不帶都無關。
M2K_BASE = os.environ.get("M2K_BASE", "https://mail.gss.com.tw")


SCHED_PATH = "/cgi-bin/cal/calsrv/schedule/"


MAX_SCHED_PEOPLE = 30          # 一人一支請求，一次最多查幾人


REPLY_ZH = {0: "未回覆", 1: "已接受", 2: "已拒絕", 3: "暫定"}   # attendee_reply_status（實機樣本推得）


COOKIE_HOWTO = ("從已登入的 webmail 頁面開 DevTools → Network → 點任一個對 mail.gss.com.tw 的請求 → "
                "Request Headers → 複製『整串』Cookie 的值（要含 _oauth2_proxy_0／_oauth2_proxy_1 等 SSO 閘門 cookie，"
                "只抄 key 不行；key 本身不用，伺服器會用應用程式專用密碼自己換新的）")


NO_COOKIE_HINT = ("查他人行事曆需要 webmail 登入狀態（排程端點不吃 CalDAV 密碼；mail 前面有 SSO 閘門，"
                  "只帶 key 會被導去 /oauth2/start）。" + COOKIE_HOWTO + "：\n"
                  "  stdio 模式：設環境變數 M2K_COOKIE；HTTP 模式：請求帶 X-M2K-Cookie 標頭；\n"
                  "  OAuth 模式：重新連接時在登入頁貼上。閘門 Cookie 失效或過期時需重貼。\n"
                  "或改用 webmail「m2k 助手」使用者腳本的「查看與會者空檔」。")


def _gate_rejected(code):
    """HTTP 3xx＝請求被 SSO 閘門導去登入：Cookie 缺 _oauth2_proxy* 或閘門 session 已失效。
    HTTP 401/403＝被存取規則擋下：Cookie 失效，或這台伺服器的來源 IP 被擋。
    回 M2KSessionExpired，否則 None。自動換來的 session 失效時，_others_schedule 會據此重新登入一次
    （與舊行為一致；登入失敗有 120 秒負快取，重登過不了閘門也不會一直送密碼）。"""
    if code in (401, 403):
        return M2KSessionExpired(f"webmail 拒絕了請求（HTTP {code}）：Cookie 失效或過期，或這台伺服器的來源 IP／存取規則被擋。"
                        "同一組 Cookie 在瀏覽器查得到、這裡不行，就偏向來源 IP 被擋。")
    if 300 <= code < 400:
        return M2KSessionExpired(f"webmail 的 SSO 閘門沒接受這組 Cookie（HTTP {code}，導向登入）。"
                        "多半是缺 _oauth2_proxy_* 或閘門 session 已失效、過期；" + COOKIE_HOWTO + "。")
    return None


def _epoch(t):
    """naive 視為台北牆鐘時間 → epoch 秒。"""
    if t.tzinfo is None:
        t = t.replace(tzinfo=TW_TZ)
    return int(t.timestamp())


def date_field(v):
    """全天事件的 dstart/dend（排程端點與原生 feeds 同一種形狀）→ date。
    實測排程端點給 'YYYY/MM/DD'；YYYYMMDD 與 epoch 秒也一併接。"""
    s = str(v).strip()
    if re.fullmatch(r"-?\d{9,}", s):
        return dt.datetime.fromtimestamp(int(s), TW_TZ).date()
    m = re.match(r"(\d{4})\D?(\d{1,2})\D?(\d{1,2})", s)
    if not m:
        raise M2KError(f"看不懂伺服器回的全天日期：{v!r}")
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _sched_span(i):
    """排程端點一筆 instance → (start, end, allday)，台北 naive。
    全天事件沒有 dtstart/dtend，只有 dstart/dend（dend 為排他日；缺或不晚於 dstart 當單日）。"""
    if i.get("dtstart") is None and i.get("dstart"):
        sd = date_field(i["dstart"])
        ed = date_field(i["dend"]) if i.get("dend") else sd
        if ed <= sd:
            ed = sd + dt.timedelta(days=1)
        return dt.datetime.combine(sd, dt.time()), dt.datetime.combine(ed, dt.time()), True
    s0 = dt.datetime.fromtimestamp(int(i["dtstart"]), TW_TZ).replace(tzinfo=None)
    e0 = dt.datetime.fromtimestamp(int(i.get("dtend") or i["dtstart"]), TW_TZ).replace(tzinfo=None)
    return s0, e0, False


def parse_schedule(data, who):
    """排程端點 JSON → 事件清單（台北 naive、依開始排序）。
    每筆 dict(start, end, allday, summary, organizer, status, busy)：
    status 是 REPLY_ZH 的中文，該人不在與會者名單（自建）為「自建」；
    busy 依 CONTEXT.md「忙碌時段」：已拒絕不算，其餘（含暫定）都算。
    dtstart/dtend 直接是 epoch 秒，不可加 offset（實測；offset 有時是字串）。
    全天事件改給 dstart/dend 日期（見 _sched_span）。"""
    import json
    code = int(data.get("rspCode") or 0)
    if code == -100:   # Invalid Session（實測）：cookie 壞了或過期
        raise M2KSessionExpired("webmail Cookie 無效或已過期，請從已登入的瀏覽器重新複製整串 Cookie"
                       "（要含 _oauth2_proxy_*；沒有 SSO 閘門的環境才需要 key=）。")
    if code == -102:   # 實測：查無帳號時 rspMsg 為空；路徑打錯時 rspMsg 是 "unknown request."
        msg = (data.get("rspMsg") or "").strip()
        if not msg:
            raise M2KNoAccount(f"查無此帳號：{who}")
        raise M2KError(f"排程端點拒絕請求（{msg}）")
    if code != 0:
        raise M2KError(f"排程端點回 rspCode {code} {data.get('rspMsg') or ''}".rstrip())
    w = who.strip().lower()
    out = []
    for i in data.get("instances") or []:
        try:
            s0, e0, allday = _sched_span(i)
        except (KeyError, TypeError, ValueError, M2KError) as err:
            # 只說「有一筆解析失敗」的話，沒人判斷得出影響誰的忙碌時段、也無從追查。
            # 帶上是誰、哪一筆（主旨與原始 dtstart），才有辦法回頭確認。
            note(f"{who} 的行程有一筆時間解析失敗，已跳過"
                 f"（主旨「{str(i.get('summary') or '（無主旨）')[:40]}」、"
                 f"原始 dtstart={i.get('dtstart')!r}）", err)
            continue
        att = i.get("attendee") or []
        if isinstance(att, str):
            try:
                att = json.loads(att)
            except ValueError:
                att = []
        me = next((a for a in att if isinstance(a, dict)
                   and re.sub(r"^mailto:", "", str(a.get("attendee", "")), flags=re.I).strip().lower() == w), None)
        status = "自建" if me is None else REPLY_ZH.get(me.get("attendee_reply_status"), "未回覆")
        out.append({
            "start": s0, "end": e0, "allday": allday,
            "summary": str(i.get("summary") or "(無標題)"),
            "organizer": re.sub(r"^mailto:", "", str(i.get("organizer") or ""), flags=re.I),
            "status": status,
            "busy": status != "已拒絕",
        })
    out.sort(key=lambda x: x["start"])
    return out


# 用 CalDAV 那組帳號＋應用程式專用密碼，向 /cgi-bin/login 換一個 webmail session cookie（key）。
# 實測：純 POST USERID+PASSWD 即可，不需 challenge；換到的 key 打排程端點正常。
# 這讓「查他人行事曆」不必再手動貼 cookie——用已設定的同一組憑證即可，風險不變（單一用途、可撤銷）。
_LOGIN_PATH = "/cgi-bin/login"


_SESSION_TTL = 600            # 換到的 cookie 快取 10 分鐘，避免每次呼叫都重登


_session_cache = {}           # (帳號, 密碼指紋, 閘門 cookie 指紋) -> (cookie_str, expiry_epoch)


_session_lock = threading.Lock()


# 同一組憑證的登入一次只送一個：並行的工具呼叫（例如一次查好幾個人）同時沒命中快取時，
# 後到的等前一個登入的結果，不再各自 POST 密碼。密碼錯時這很要緊——每多送一次錯誤密碼，
# 都離上游封鎖本伺服器 IP 更近一步（見 m2k_guard.AUTH_FAIL_LIMIT）
_login_locks: dict = {}       # 同 _session_cache 的 key -> threading.Lock


def _login_lock(key):
    with _session_lock:
        lk = _login_locks.get(key)
        if lk is None:
            if len(_login_locks) > 1000:
                for old in [k for k, v in _login_locks.items() if not v.locked()]:
                    del _login_locks[old]
            lk = _login_locks[key] = threading.Lock()
        return lk


# 登入失敗也快取一小段時間：SSO 閘門擋著時每次工具呼叫都再 POST 一次密碼毫無意義，
# 還會讓共用的來源 IP 白白多一筆登入請求（force 也一樣——剛失敗就強制重登只會再失敗）
_LOGIN_FAIL_TTL = 120


_login_fail_cache = {}        # (帳號, 密碼指紋) -> (錯誤訊息, expiry_epoch)


_GATE_COOKIE_NAME = re.compile(r"_oauth2_proxy(_\d+)?")


# RFC 6265 的 cookie-octet：ASCII、無空白／引號／逗號／分號／反斜線。貼上時夾到全形分號之類，
# 值就會含不合法字元（送出時才丟 UnicodeEncodeError），所以挑的時候就擋掉
_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]+")


def gate_cookie(raw):
    """從貼上的整串 Cookie 挑出 SSO 閘門（oauth2-proxy）的 session cookie，沒有回空字串。
    其餘都丟掉：key 短效，伺服器會用應用程式專用密碼自己換新的；_oauth2_proxy_csrf 只活 15 分鐘、
    登入完就沒用。"""
    raw = (raw or "").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw[7:]
    pairs = []
    for part in raw.split(";"):
        name, sep, val = part.strip().partition("=")
        if sep and _GATE_COOKIE_NAME.fullmatch(name) and _COOKIE_VALUE.fullmatch(val):
            pairs.append(f"{name}={val}")
    return "; ".join(pairs)


GATE_FILE_DEFAULT = "/data/gate-cookie"


# 路徑 -> ((mtime_ns, size, inode, ctime_ns), 閘門 cookie)：檔案一改就重讀，不必重啟。
# 簽章含 inode／ctime，所以「寫新檔再 mv 蓋過去」（inode 變）即使大小與 mtime 一樣也會重讀
_gate_file_cache: dict = {}


def shared_gate():
    """部署端共用的 SSO 閘門 cookie（管理者把已登入瀏覽器的整串 Cookie 存進 M2K_GATE_COOKIE_FILE，
    預設 /data/gate-cookie）。只共用「閘門通行證」：每個人仍用自己的應用程式專用密碼換自己的 key，
    讀寫都是本人身分。沒有檔案、讀不到、裡面沒有閘門 cookie 都回空字串（後兩者會留稽核日誌）。"""
    path = os.environ.get("M2K_GATE_COOKIE_FILE", GATE_FILE_DEFAULT)
    try:
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns)
        hit = _gate_file_cache.get(path)
        if hit and hit[0] == sig:
            return hit[1]
        with open(path, encoding="utf-8-sig") as f:      # 記事本存檔會帶 BOM
            raw = f.read(64 * 1024)
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as err:         # 權限不對、不是文字檔：管理者放了卻沒生效，要看得到
        audit(f"m2k-shared-gate-unreadable {type(err).__name__}", key=("sharedgate-unreadable", path), every=3600)
        return ""
    gate = gate_cookie(raw)
    if raw.strip() and not gate:
        audit("m2k-shared-gate-unusable file_has_no_oauth2_proxy_cookie", key=("sharedgate-bad", path), every=3600)
    _gate_file_cache[path] = (sig, gate)
    return gate


_SHARED_FAIL_TTL = 900        # 共用閘門下「沒拿到 key」的負快取：多半不是密碼問題，別每 2 分鐘就送一次密碼


def login_cookie(auth, gate="", track=True):
    """POST /cgi-bin/login 換 webmail session。回可直接當 Cookie 標頭送的字串：
    有 gate（使用者貼的 _oauth2_proxy* 閘門 cookie）就是 '<gate>; key=<值>'，否則 'key=<值>'。
    閘門 cookie 要跟著登入請求一起送，否則請求在驗證密碼之前就被導去 SSO；失敗丟 M2KError。
    track：Mail2000 回「沒拿到 session」（多半是密碼不對）算一次憑證失效、拿到 key 算成功，與 CalDAV 共用
    同一個計數（有閘門 cookie 時錯的密碼才送得到 Mail2000，不計的話撤銷的密碼會每 2 分鐘送一次）；
    OAuth /login 傳 False。"""
    import requests
    url, user, pwd = auth
    headers = {"User-Agent": "Mozilla/5.0 (m2k-calendar)",
               "Referer": M2K_BASE + _LOGIN_PATH + "?index=1&lang=tw"}
    shared = bool(gate) and gate == shared_gate()        # 用的是部署端的共用通行證，不是使用者自己貼的
    if gate:
        headers["Cookie"] = gate
    try:
        sess = requests.Session()
        resp = sess.post(M2K_BASE + _LOGIN_PATH,
                         data={"USERID": user, "PASSWD": pwd, "lang": "tw"},
                         headers=headers, timeout=30, allow_redirects=False)
    except requests.RequestException as err:
        e = M2KError(f"webmail 登入連線失敗：{err}")
        # 連不上（密碼還沒送出）：session_cookie 不快取這種失敗。讀取逾時不算——那時密碼已經送出去了
        # 連線被對方在收完請求後切斷（包著 ProtocolError）同樣算已送出
        from urllib3.exceptions import ProtocolError
        e.transient = (isinstance(err, requests.ConnectionError)
                       and not isinstance(err.args[0] if err.args else None, ProtocolError))
        if track:
            release_probe(user, pwd)
        raise e
    key = sess.cookies.get("key")
    if not key:
        # 3xx／401／403 是閘門或存取規則，與密碼對錯無關，不算憑證失效（只放掉試探名額）
        if track and (300 <= resp.status_code < 400 or resp.status_code in (401, 403)):
            release_probe(user, pwd)
        loc = resp.headers.get("Location", "")
        if 300 <= resp.status_code < 400 and loc:
            from urllib.parse import urlparse
            path = urlparse(loc).path or loc
            if path.startswith("/oauth2/"):
                # 實測：被轉去 oauth2-proxy 發生在驗證密碼之前，換不到跟密碼對錯無關
                if shared:
                    # 使用者自己修不了：講清楚該找誰，並留一行給管理者看的日誌
                    audit("m2k-shared-gate-rejected", key=("sharedgate-rejected",), every=600)
                    raise M2KError("部署的共用 SSO 閘門 Cookie 已失效或過期，與你的帳密無關；請通知管理者更新。"
                                   "也可以重新連接 connector，在登入頁貼上你自己的 Cookie。")
                if gate:
                    raise M2KError(f"webmail 的 SSO 閘門沒接受貼上的 Cookie（登入入口被導向 {path}）："
                                   "閘門 session 已失效或過期，與帳號或密碼對錯無關；" + COOKIE_HOWTO + "。"
                                   + ("此部署另有共用通行證：OAuth 重新連接時把 Cookie 欄留空即可改用。"
                                      if shared_gate() else ""))
                raise M2KError(f"webmail 登入入口被導向 {path}（SSO 閘門），"
                               "無法用帳密自動換 session，需要先提供 SSO 閘門的 Cookie；"
                               "與帳號或密碼對錯無關。" + COOKIE_HOWTO + "。")
            # 其他轉址不知道是什麼（Mail2000 錯誤密碼時是否也 302 回登入頁沒有紀錄），不下結論
            raise M2KError(f"webmail 登入被導向 {path}（HTTP {resp.status_code}），沒拿到 session；"
                           "原因不明，可能是登入流程改了，也可能是帳密不對。")
        if resp.status_code in (401, 403):
            raise M2KError(f"webmail 登入被拒（HTTP {resp.status_code}）：多半是這台伺服器的來源 IP "
                           "或存取規則被擋，不是密碼錯。")
        if track:
            # 共用閘門是別人的 SSO 身分：webmail 若把 session 綁在閘門身分上，這裡的「沒拿到 key」
            # 可能與密碼無關，計入會連 CalDAV 一起擋這個人 15 分鐘，所以只放掉試探名額
            if shared:
                release_probe(user, pwd)
            else:
                record_auth_failure(user, pwd, via="weblogin")
        e = M2KError(f"webmail 登入沒拿到 session（HTTP {resp.status_code}；"
                     "帳號或應用程式專用密碼可能不對" + ("；此部署使用共用 SSO 閘門通行證，"
                                           "確定密碼正確仍失敗請通知管理者" if shared else "") + "）。")
        if shared:
            e.retry_after = _SHARED_FAIL_TTL
        raise e
    if track:
        record_auth_ok(user, pwd)
    return f"{gate}; key={key}" if gate else f"key={key}"


def session_cookie(auth, force=False, gate="", track=True):
    """取一個可用的 webmail cookie（帶快取）。auth=(url,user,pwd)；缺 user/pwd 回空字串。
    gate＝使用者貼的 SSO 閘門 cookie（見 gate_cookie），快取與登入失敗負快取都連它一起算指紋。"""
    if not auth or not auth[1] or not auth[2]:
        return ""
    # key 含密碼指紋：HTTP 模式任何人都能帶 Basic 標頭，只用帳號當 key 的話，
    # 別人用亂打的密碼就能毒化（登入失敗快取）或借走（session 快取）受害者的快取
    key = _cred_key(auth[1], auth[2]) + (hashlib.sha256(gate.encode("utf-8")).hexdigest()[:16] if gate else "",)
    now = time.time()
    with _session_lock:
        bad = _login_fail_cache.get(key)
        if bad and bad[1] > now:
            raise M2KError(bad[0])
        if not force:
            hit = _session_cache.get(key)
            if hit and hit[1] > now:
                return hit[0]
    with _login_lock(key):
        # 等鎖期間別人可能已經登入好（或失敗）：再看一次。force 時只認「這次呼叫開始之後」才存的
        with _session_lock:
            bad = _login_fail_cache.get(key)
            if bad and bad[1] > now:
                raise M2KError(bad[0])
            hit = _session_cache.get(key)
            if hit and hit[1] > now and (not force or hit[1] - _SESSION_TTL >= now):
                return hit[0]
        try:
            ck = login_cookie(auth, gate, track)      # 不在 _session_lock 內做網路呼叫
        except M2KError as err:
            if not getattr(err, "transient", False):     # 連線錯誤沒送出密碼，不必快取
                done = time.time()
                with _session_lock:
                    if len(_login_fail_cache) > 1000:
                        for old in [x for x, (_m, t) in _login_fail_cache.items() if t <= done]:
                            del _login_fail_cache[old]
                    _login_fail_cache[key] = (str(err), done + getattr(err, "retry_after", _LOGIN_FAIL_TTL))
            raise
        done = time.time()
        with _session_lock:
            if len(_session_cache) > 1000:            # 過期的不會再用到，別讓記憶體一直長
                for old in [x for x, (_c, t) in _session_cache.items() if t <= done]:
                    del _session_cache[old]
            _session_cache[key] = (ck, done + _SESSION_TTL)
            _login_fail_cache.pop(key, None)
        return ck


def _sched_get(cookie, email, st, et):
    """實際打排程端點。拆出來讓測試能換掉。回 (status_code, content_type, text)。"""
    import requests
    from urllib.parse import quote
    r = requests.get(M2K_BASE + SCHED_PATH + quote(email, safe="") + "/instances",
                     params={"starttime": st, "endtime": et},
                     headers={"Cookie": cookie, "Referer": M2K_BASE + "/",
                              "User-Agent": "Mozilla/5.0 (m2k-calendar)"},
                     timeout=20, allow_redirects=False)
    return r.status_code, r.headers.get("content-type", ""), r.text


def fetch_schedule(cookie, email, s, e):
    """查一位同事在 [s, e) 的行程。沒 cookie、cookie 失效（被導去登入/410/回 HTML）都丟 M2KError 明講。"""
    import json
    if not (cookie or "").strip():
        raise M2KError(NO_COOKIE_HINT)
    code, ctype, text = _sched_get(cookie.strip(), email, _epoch(s), _epoch(e))
    gate = _gate_rejected(code)
    if gate:
        raise gate
    if code != 200 or "json" not in ctype.lower():
        raise M2KSessionExpired(f"webmail Cookie 無效或已過期（HTTP {code}），請從已登入的瀏覽器重新複製。")
    try:
        data = json.loads(text)
    except ValueError:
        raise M2KSessionExpired("排程端點回應不是 JSON，Cookie 可能已過期。")
    return parse_schedule(data, email)


# ---------- 公用行事曆：會議室、公務車、設備（需 webmail Cookie） ----------
# 它們不是帳號：拿 id 打排程端點回「查無此帳號」（rspCode -102，實測），CalDAV 也列不到，
# 只有 webmail 自己用的 feeds 端點查得到。id 長得像 email（<編號>@<網域>）；
# instances 與排程端點同一種形狀（dtstart/dtend 為 epoch 秒，全天給 dstart/dend），沿用 parse_schedule。
PUBLIC_FEEDS = "/cgi-bin/cal/calsrv/feeds/default/public/"


def _feeds_get(cookie, path, params=None):
    """實際打 feeds 端點。拆出來讓測試能換掉。回 (status_code, content_type, text)。"""
    import requests
    r = requests.get(M2K_BASE + path, params=params,
                     headers={"Cookie": cookie, "Referer": M2K_BASE + "/",
                              "User-Agent": "Mozilla/5.0 (m2k-calendar)"},
                     timeout=20, allow_redirects=False)
    return r.status_code, r.headers.get("content-type", ""), r.text


def _feeds_json(cookie, path, params=None):
    import json
    import requests
    if not (cookie or "").strip():
        raise M2KError(NO_COOKIE_HINT)
    try:
        code, ctype, text = _feeds_get(cookie.strip(), path, params)
    except requests.RequestException as err:
        # 轉成 M2KError（不是 M2KSessionExpired）：一次查好幾間時只算那一間查不到，也不去重換 session
        raise M2KError(f"連線 webmail 行事曆失敗或逾時（{err}）")
    gate = _gate_rejected(code)
    if gate:
        raise gate
    if code != 200 or "json" not in ctype.lower():
        raise M2KSessionExpired(f"webmail Cookie 無效或已過期（HTTP {code}），請從已登入的瀏覽器重新複製。")
    try:
        return json.loads(text)
    except ValueError:
        raise M2KSessionExpired("行事曆回應不是 JSON，Cookie 可能已過期。")


def public_calendars(cookie):
    """列出公用行事曆。回 [{"id", "name"}]，保持伺服器順序。"""
    data = _feeds_json(cookie, PUBLIC_FEEDS)
    code = int(data.get("rspCode") or 0)
    if code == -100:
        raise M2KSessionExpired("webmail Cookie 無效或已過期，請從已登入的瀏覽器重新複製整串 Cookie"
                       "（要含 _oauth2_proxy_*；沒有 SSO 閘門的環境才需要 key=）。")
    if code != 0:
        raise M2KError(f"公用行事曆清單回 rspCode {code} {data.get('rspMsg') or ''}".rstrip())
    return [{"id": str(c["id"]), "name": str(c.get("display_name") or c["id"])}
            for c in data.get("calendars") or [] if c.get("id")]


def fetch_public(cookie, cal_id, s, e):
    """查一本公用行事曆在 [s, e) 的預約，形狀同 fetch_schedule。
    行事曆本身不在與會者名單裡，parse_schedule 會把每筆都當「自建」、算忙碌。"""
    from urllib.parse import quote
    data = _feeds_json(cookie, PUBLIC_FEEDS + quote(cal_id, safe="@") + "/events/instances/",
                       {"starttime": _epoch(s), "endtime": _epoch(e)})
    return parse_schedule(data, cal_id)


def match_public(cals, names):
    """依名稱找公用行事曆：名稱或 id 完全相同就只取那本；否則取名稱含該關鍵字的全部
    （「3F」→ 3F 的每一間）。不分大小寫。回 (命中的行事曆（去重、保持順序）, 沒命中的名稱)。"""
    hits, seen, missing = [], set(), []
    for raw in names or []:
        n = (raw or "").strip().lower()
        if not n:
            continue
        found = ([c for c in cals if n in (c["id"].lower(), c["name"].strip().lower())]
                 or [c for c in cals if n in c["name"].lower()])
        if not found:
            missing.append(raw.strip())
        for c in found:
            if c["id"] not in seen:
                seen.add(c["id"])
                hits.append(c)
    return hits, missing


_STATUS_PARTSTAT = {"已接受": "ACCEPTED", "暫定": "TENTATIVE",
                    "已拒絕": "DECLINED", "未回覆": "NEEDS-ACTION"}


def schedule_events_json(events, who):
    """排程端點的事件（parse_schedule 的輸出）→ 行事曆 UI 吃的形狀（同 events_json）。

    對方沒分享行事曆時，UI 改用排程端點顯示——他人行事曆不論怎麼取得都是同一個
    概念（見 CONTEXT.md）。排程端點給的資料較少：沒有 uid、地點、描述、與會者名單，
    所以這些欄位留空；該人自己的出席狀態放進 attendees，暫定／已拒絕才看得出來。
    UI 對他人的事件本來就唯讀，合成的 uid 只拿來當畫面上的 key。"""
    out = []
    for i, ev in enumerate(events or []):
        s0, e0 = ev["start"], ev["end"]
        # parse_schedule 已依排程端點的全天旗標算好；沒有這個欄位（舊呼叫端）才用時間猜。
        # 只用時間猜的話，00:00 到隔天 00:00 的一般會議也會被當成全天
        allday = ev["allday"] if "allday" in ev else (
            s0.hour == s0.minute == 0 and e0.hour == e0.minute == 0 and e0 > s0)
        fmt = "%Y-%m-%d" if allday else "%Y-%m-%d %H:%M"
        partstat = _STATUS_PARTSTAT.get(ev.get("status", ""))
        out.append({
            "uid": f"sched:{who}:{s0:%Y%m%dT%H%M}:{i}",
            "summary": ev.get("summary") or "(無標題)",
            "start": s0.strftime(fmt),
            "end": e0.strftime(fmt),
            "allday": allday,
            "location": "", "description": "",
            "organizer": ev.get("organizer") or "",
            "rrule": "",
            "attendees": ([{"name": who, "email": who, "partstat": partstat}]
                          if partstat else []),
        })
    return out


def busy_periods(events):
    """排程事件 → 可餵給 free_slots 的 (start, end) 清單。"""
    return [(ev["start"], ev["end"]) for ev in events if ev["busy"]]


def render_schedule(by_person):
    """{email: 事件清單 或 M2KError} → 依人、依天分組的文字。"""
    out = []
    for who, evs in by_person.items():
        out.append(f"\n👤 {who}")
        if isinstance(evs, Exception):
            out.append(f"   ⚠ 查不到：{evs}")
            continue
        if not evs:
            out.append("   （此期間沒有行程）")
            continue
        cur = None
        for ev in evs:
            if ev["start"].date() != cur:
                cur = ev["start"].date()
                out.append(f"   📅 {cur.isoformat()} (週{_WK[cur.weekday()]})")
            if ev.get("allday"):
                last = ev["end"] - dt.timedelta(days=1)   # end 是排他日
                span = "全天" if last <= ev["start"] else f"全天 {ev['start']:%m/%d}–{last:%m/%d}"
            elif ev["end"] - ev["start"] < dt.timedelta(days=1):
                span = f"{ev['start']:%H:%M}–{ev['end']:%H:%M}"
            else:
                span = f"{ev['start']:%m/%d %H:%M}–{ev['end']:%m/%d %H:%M}"
            tag = "" if ev["status"] in ("自建", "已接受") else f" [{ev['status']}]"
            org = f"  召集:{ev['organizer']}" if ev["organizer"] and ev["organizer"].lower() != who.lower() else ""
            out.append(f"      {span:<13} {ev['summary']}{tag}{org}")
    return "\n".join(out).strip() or "（無）"
