#!/usr/bin/env python3
"""
m2kcal — Mail2000 (m2k) 行事曆 CLI
透過標準 CalDAV 協定查詢與建立會議，不需爬網頁。

伺服器分析結果:
  m2k = Openfind Mail2000, 後端為 SabreDAV (標準 CalDAV / RFC 4791)
  CalDAV base URL: https://mail.gss.com.tw/cgi-bin/cal/caldav/
  認證方式       : HTTP Basic (Mail2000 帳號 + 密碼)

安裝相依套件:
  pip install caldav icalendar

認證設定 (擇一，切勿把密碼寫進程式碼):
  匯出環境變數:
    export M2K_URL="https://mail.gss.com.tw/cgi-bin/cal/caldav/"
    export M2K_USER="you@example.com"
    export M2K_PASS="你的密碼或應用程式專用密碼"
  或不設 M2K_PASS，執行時會安全地互動輸入 (getpass)。

使用範例:
  python3 src/m2kcal.py cals                       # 列出你有哪些日曆
  python3 src/m2kcal.py agenda --days 7            # 未來 7 天的會議
  python3 src/m2kcal.py list --start 2026-07-01 --end 2026-07-31
  python3 src/m2kcal.py book --title "專案週會" \
      --start "2026-07-08 14:00" --end "2026-07-08 15:00" \
      --location "3F 會議室" --desc "討論進度"
"""
import os
import re
import sys
import time
import argparse
import getpass
import datetime as dt
import uuid

# 拆出去的部分在這裡重新匯出，既有的 m2kcal.X 用法（server、m2kfree、m2knative、測試）照舊可用
from m2k_core import (
    TW_TZ as TW_TZ,
    M2KError as M2KError,
    AUTH_REJECTED_HINT as AUTH_REJECTED_HINT,
    M2KNotFound as M2KNotFound,
    M2KSessionExpired as M2KSessionExpired,
    M2KNoAccount as M2KNoAccount,
    M2KAuthRejected as M2KAuthRejected,
    _notes as _notes,
    _NOTES_MAX as _NOTES_MAX,
    clear_notes as clear_notes,
    note as note,
    take_notes as take_notes,
    SCHED_WORKERS as SCHED_WORKERS,
    run_parallel as run_parallel,
)
from m2k_ics import (
    parse_when as parse_when,
    _fmt_dt_line as _fmt_dt_line,
    _ical_unescape as _ical_unescape,
    parse_ics as parse_ics,
    TZID as TZID,
    _zulu as _zulu,
    _local_wall as _local_wall,
    _ical_escape as _ical_escape,
    _line_safe as _line_safe,
    _fold as _fold,
    build_ics as build_ics,
    _BYDAY_TOKEN as _BYDAY_TOKEN,
    compose_rrule as compose_rrule,
)
from m2k_render import (
    _WK as _WK,
    _BYDAY as _BYDAY,
    _FREQ as _FREQ,
    _rrule_text as _rrule_text,
    _addr as _addr,
    _event_rows as _event_rows,
    events_json as events_json,
    _URL_RE as _URL_RE,
    _linkify as _linkify,
    render_grouped as render_grouped,
    _PS_ZH as _PS_ZH,
    render_detail as render_detail,
    render_board_html as render_board_html,
)
from m2k_guard import (
    _audit_seen as _audit_seen,
    _audit_lock as _audit_lock,
    log_field as log_field,
    audit as audit,
    AUTH_FAIL_LIMIT as AUTH_FAIL_LIMIT,
    AUTH_BLOCK_SECONDS as AUTH_BLOCK_SECONDS,
    _auth_fail as _auth_fail,
    _probing as _probing,
    _auth_fail_lock as _auth_fail_lock,
    _cred_key as _cred_key,
    cred_blocked as cred_blocked,
    record_auth_failure as record_auth_failure,
    record_auth_ok as record_auth_ok,
    release_probe as release_probe,
)
from m2k_webmail import (
    M2K_BASE as M2K_BASE,
    SCHED_PATH as SCHED_PATH,
    MAX_SCHED_PEOPLE as MAX_SCHED_PEOPLE,
    REPLY_ZH as REPLY_ZH,
    COOKIE_HOWTO as COOKIE_HOWTO,
    NO_COOKIE_HINT as NO_COOKIE_HINT,
    _gate_rejected as _gate_rejected,
    _epoch as _epoch,
    date_field as date_field,
    _sched_span as _sched_span,
    parse_schedule as parse_schedule,
    _LOGIN_PATH as _LOGIN_PATH,
    _SESSION_TTL as _SESSION_TTL,
    _session_cache as _session_cache,
    _session_lock as _session_lock,
    _LOGIN_FAIL_TTL as _LOGIN_FAIL_TTL,
    _login_fail_cache as _login_fail_cache,
    _GATE_COOKIE_NAME as _GATE_COOKIE_NAME,
    _COOKIE_VALUE as _COOKIE_VALUE,
    gate_cookie as gate_cookie,
    GATE_FILE_DEFAULT as GATE_FILE_DEFAULT,
    _gate_file_cache as _gate_file_cache,
    shared_gate as shared_gate,
    _SHARED_FAIL_TTL as _SHARED_FAIL_TTL,
    login_cookie as login_cookie,
    session_cookie as session_cookie,
    _sched_get as _sched_get,
    fetch_schedule as fetch_schedule,
    PUBLIC_FEEDS as PUBLIC_FEEDS,
    _feeds_get as _feeds_get,
    _feeds_json as _feeds_json,
    public_calendars as public_calendars,
    fetch_public as fetch_public,
    match_public as match_public,
    _STATUS_PARTSTAT as _STATUS_PARTSTAT,
    schedule_events_json as schedule_events_json,
    busy_periods as busy_periods,
    render_schedule as render_schedule,
)



def use_site_timezone():
    """讓行程時區跟著站台（台北），只在程式入口呼叫。

    程式各處的 naive datetime（parse_when、datetime.now()、date.today()）都當台北牆鐘時間用，
    但 caldav 把 naive 時間當「系統時區」換成 UTC。容器預設是 UTC，沒設 TZ 時查詢區間會晚 8 小時
    （查 12/21 整天＝查台北 08:00 到隔天 08:00），清晨的會議查不到，now() 與 today() 也差 8 小時。
    不在 import 時改：重拿通行證的 sidecar 也 import 這個模組，它的 TZ 有自己的用途（活動時段）。
    已經明確設了 TZ 就照用。"""
    if os.environ.get("TZ"):
        return
    os.environ["TZ"] = "Asia/Taipei"
    if hasattr(time, "tzset"):      # Windows 沒有 tzset
        time.tzset()

def _caldav():
    """延遲載入 caldav。ICS 產生/解析、時間處理這些純函式用不到它，
    頂層 import 會讓「離線測試」也被迫安裝 CalDAV 相關套件
    ——先前 tests/test_m2k.py 就是因此整批跑不起來（21 個受測函式全是純函式）。
    丟 M2KError 而不是 sys.exit：MCP server 不該因為缺套件被整個殺掉。"""
    try:
        import caldav
    except ImportError:
        raise M2KError("需要 caldav 套件，請先執行:  pip install caldav icalendar")
    return caldav


def _not_found_error():
    """caldav 的 NotFoundError 類別（延遲載入，理由同 _caldav）。"""
    from caldav.lib import error as caldav_error
    return caldav_error.NotFoundError


def _credential_rejected(err, url=None) -> bool:
    """這個例外是不是「上游驗證了這組帳密並回 401」。caldav 對 401 與 403 都丟
    AuthorizationError，但只有 401 是帳密被拒；403 是存取規則／來源 IP，
    不能算到使用者的密碼頭上（見 cred_blocked）。url＝原本要連的 CalDAV 網址：
    若 401 來自被導去的別條路徑（例如 SSO 閘門 /oauth2/…），那是閘門回的，不是 mail 伺服器驗證了這組帳密後拒絕，也不算。"""
    from urllib.parse import urlparse
    from caldav.lib import error as caldav_error
    if not isinstance(err, caldav_error.AuthorizationError):
        return False
    err_url = getattr(err, "url", None)
    if err_url and url:
        base = urlparse(url).path.rstrip("/")
        if base and not urlparse(str(err_url)).path.startswith(base):
            return False
    status = getattr(err, "status", None)          # 新版 caldav 才有 status；沒有就退回看 reason 文字（有測試）
    if status is not None:
        return status == 401
    text = str(err).lower()
    return ("401" in text or "unauthorized" in text) and "403" not in text and "forbidden" not in text

DEFAULT_URL = "https://mail.gss.com.tw/cgi-bin/cal/caldav/"














# ---------- .env 載入（不需額外套件）----------
def load_dotenv(path=None):
    """讀取 .env（KEY=VALUE，每行一組），寫入 os.environ（不覆蓋既有的）。
    找尋順序：指定路徑 → 目前工作目錄 → 本程式所在目錄 → 專案根目錄（src 的上層）。"""
    candidates = []
    if path:
        candidates.append(path)
    here = os.path.dirname(os.path.abspath(__file__))
    candidates.append(os.path.join(os.getcwd(), ".env"))
    candidates.append(os.path.join(here, ".env"))
    candidates.append(os.path.join(os.path.dirname(here), ".env"))
    for p in candidates:
        if not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                os.environ.setdefault(key, val)  # 既有環境變數優先
        return p
    return None


# ---------- 認證 ----------
_CREDS = None


def _interactive() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):     # stdin 被關掉或換成沒有 isatty 的物件
        return False


def creds():
    """回傳 (url, user, pwd)，快取；缺就互動輸入。"""
    global _CREDS
    if _CREDS:
        return _CREDS
    url = os.environ.get("M2K_URL", DEFAULT_URL)
    if not (os.environ.get("M2K_USER") and os.environ.get("M2K_PASS")) and not _interactive():
        # stdio 模式的 MCP server：stdin 是協定本身，input() 會吃掉用戶端的訊息、server 卡住
        raise M2KError("沒有設定帳密：請在環境變數或 .env 設 M2K_USER 與 M2K_PASS（應用程式專用密碼）。")
    user = os.environ.get("M2K_USER") or input("Mail2000 帳號 (e.g. name@example.com): ").strip()
    pwd = os.environ.get("M2K_PASS") or getpass.getpass("應用程式專用密碼 (輸入不會顯示): ")
    _CREDS = (url, user, pwd)
    return _CREDS


def parse_basic_auth(header):
    """解析 'Basic <base64(user:pwd)>' 標頭，回 (user, pwd)。
    供 MCP HTTP 模式 pass-through 用；格式不對丟 M2KError。"""
    import base64
    if not header or not header.lower().startswith("basic "):
        raise M2KError("需要 Authorization: Basic <base64(帳號:應用程式專用密碼)> 標頭。")
    try:
        user, sep, pwd = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
    except Exception:
        raise M2KError("Authorization 標頭不是合法的 Base64。")
    if not sep or not user or not pwd:
        raise M2KError("Authorization 標頭內容需為 帳號:應用程式專用密碼。")
    return user, pwd










# ---------- 連線 ----------
# 讀取路徑的重試：CalDAV/IMAP 走公司網路，單次抖動就讓使用者看到失敗。
# 只用在「冪等」操作（查詢、取回）—— 寫入絕不能盲目重試：Mail2000 的 PUT
# 回 500 時事件可能已寫入（見 put_and_verify），重試會建出重複事件。
RETRY_TRIES = int(os.environ.get("M2K_RETRY_TRIES", "3"))
RETRY_BASE_DELAY = float(os.environ.get("M2K_RETRY_DELAY", "0.4"))
# 這些是「重試也不會好」的錯誤，浪費時間還延後回報，直接放棄
_NO_RETRY = ("401", "403", "unauthorized", "forbidden", "authentication")


def retry_read(fn, *, tries=None, what=""):
    """重試冪等讀取。回傳 fn() 的結果；全部失敗則丟最後一個例外。
    認證類錯誤不重試。延遲用指數退避（0.4s、0.8s…）。"""
    tries = max(1, tries or RETRY_TRIES)     # M2K_RETRY_TRIES=0 也至少試一次（否則 range(0) 會 raise None）
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as err:
            last = err
            msg = str(err).lower()
            if any(k in msg for k in _NO_RETRY):
                break
            if i < tries - 1:
                time.sleep(RETRY_BASE_DELAY * (2 ** i))
    raise last




















_IMAP_REJECT_CODES = ("AUTHENTICATIONFAILED", "EXPIRED")       # RFC 5530：帳密不對／密碼已過期
_IMAP_NOT_PASSWORD_CODES = ("UNAVAILABLE", "AUTHORIZATIONFAILED", "LIMIT", "INUSE", "SERVERBUG",
                            "CONTACTADMIN", "PRIVACYREQUIRED",
                            "ALERT")   # 認證沒問題：帳號權限、限額、伺服器問題；ALERT 是伺服器要人看的警告（如 IP 被擋）


def _imap_login_counts(err) -> "tuple[bool, str]":
    """IMAP LOGIN 的錯誤算不算「上游拒絕這組帳密」。回 (算不算, 回應文字)。
    imaplib 對 NO 丟的是伺服器原文（bytes），所以要先解碼。有 RFC 5530 回應碼先看碼；沒有碼時
    Mail2000 的措辭未知，採「寧可多算」——只排除連線中斷、BAD、狀態錯誤、明講暫時性問題的；
    因此沒有回應碼、又不像暫時性的 NO（例如帳號沒開 IMAP）仍會被算進去，要靠日誌 detail 事後確認。"""
    import imaplib
    raw = err.args[0] if err.args else b""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    if isinstance(err, imaplib.IMAP4.abort) or "command error" in text or "illegal in state" in text:
        return False, text
    m = re.match(r"\s*\[([A-Za-z-]+)", text)
    code = m.group(1).upper() if m else ""
    if code in _IMAP_REJECT_CODES:
        return True, text
    if code in _IMAP_NOT_PASSWORD_CODES:
        return False, text
    return (not re.search(r"unavailable|temporar|try (again|later)|busy|timeout|忙碌|稍後", text, re.I)), text


def _imap_login(box, user, pwd) -> None:
    """IMAP LOGIN。上游拒絕這組帳密算一次失敗、成功則歸零；其他錯誤（網路、暫時性問題）
    不算。IMAP 在 CalDAV 之前就會被打（list_invitations），不計入就永遠擋不到。"""
    import imaplib
    try:
        box.login(user, pwd)
    except imaplib.IMAP4.error as err:
        counted, text = _imap_login_counts(err)
        if counted:
            # detail 是上游原文，只為了日後確認分類對不對；萬一伺服器把 LOGIN 參數回顯，先把密碼遮掉
            record_auth_failure(user, pwd, via="imap", detail=text.replace(pwd, "***") if pwd else text)
        else:
            release_probe(user, pwd)
        raise
    except Exception:
        release_probe(user, pwd)
        raise
    record_auth_ok(user, pwd)


def connect(auth=None, track=True):
    """auth=(url, user, pwd) 可覆寫憑證（MCP HTTP 模式每請求不同人）；
    未給則走 creds()（環境變數 / .env / 互動輸入）。
    track=False：不記入憑證失效保護（OAuth /login 用——那裡有自己的節流與 fail2ban 日誌，
    且帳號是使用者剛打的、未驗證的字串，不該進稽核日誌或計數）。"""
    url, user, pwd = auth or creds()
    # timeout 必設：MCP OAuth 登入頁會等這個驗證，無 timeout 時瀏覽器端會無限轉圈
    client = _caldav().DAVClient(url=url, username=user, password=pwd, timeout=30)
    try:
        principal = client.principal()
    except Exception as e:
        if track:
            if _credential_rejected(e, url):   # 只有上游回 401 才算；403／逾時／連線錯誤不算
                record_auth_failure(user, pwd, via="caldav")
            else:
                release_probe(user, pwd)
        raise M2KError(f"登入失敗，請確認帳號密碼與 CalDAV 是否啟用: {e}")
    if track:
        record_auth_ok(user, pwd)
    return principal


def cal_name(c):
    """相容不同 caldav 版本取日曆名稱（新版用 get_display_name）。"""
    try:
        return c.get_display_name()
    except Exception:
        try:
            return c.name
        except Exception:
            return str(c)


def person_calendar(principal, email):
    """回傳指向某位同事（已把行事曆分享給你）default 日曆的 Calendar 物件。
    email 需完整帳號。CalDAV 的 principal.calendars() 只列自己 home 下的
    日曆、分享來的不在清單，故直接以 URL 存取；未分享/不存在時後續
    search 會丟 NotFoundError（404）。"""
    base = os.environ.get("M2K_URL", DEFAULT_URL).rstrip("/")
    return _caldav().Calendar(client=principal.client,
                           url=f"{base}/calendars/{email}/default/")


def pick_calendar(principal, name=None):
    cals = principal.calendars()
    if not cals:
        raise M2KError("找不到任何日曆。")
    if name:
        for c in cals:
            if (cal_name(c) or "").strip() == name:
                return c
        raise M2KError(f"找不到名為 '{name}' 的日曆。可用: " +
                       ", ".join(str(cal_name(c)) for c in cals))
    return cals[0]  # 預設第一本 (通常是主日曆)


































# ---------- 指令 ----------
def cmd_cals(args):
    p = connect()
    print("你的日曆:")
    for c in p.calendars():
        print(f"  - {cal_name(c)}")


def cmd_board(args):
    import webbrowser
    p = connect()
    cal = pick_calendar(p, args.calendar)
    start = dt.datetime.now()
    end = start + dt.timedelta(days=args.days)
    events = cal.search(start=start, end=end, event=True, expand=True)
    title = f"{cal_name(cal)}｜{start:%m/%d} 起 {args.days} 天（{len(events)} 筆）"
    doc = render_board_html(events, title)
    out = os.path.abspath(args.out)
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    print("看板已產生：", out)
    if not args.no_open:
        try:
            webbrowser.open("file://" + out)
        except Exception:
            pass


def _cli_calendar(args, p):
    """CLI：依 --person 選日曆。回 (Calendar, 顯示標籤)。
    --person 給模糊名字（fuzzy，來源為自己行事曆的往來對象）或完整 email；
    無此參數則查自己。解析失敗/未分享時印訊息並結束。"""
    person = (getattr(args, "person", "") or "").strip()
    if not person:
        cal = pick_calendar(p, args.calendar)
        return cal, cal_name(cal)
    if "@" in person:
        email = person.lower()
    else:
        matches = match_contacts(collect_contacts(pick_calendar(p)), person)
        if len(matches) != 1:
            if matches:
                print(f"「{person}」有多個候選，請改用完整 email：")
                for _s, em, rec in matches[:8]:
                    print(f"  - {rec['name'] or em.split('@')[0]} <{em}>")
            else:
                print(f"找不到「{person}」，請確認名字或改用完整 email。")
            sys.exit(1)
        email = matches[0][1]
    cal = person_calendar(p, email)
    try:  # 未分享→404
        cal.search(start=dt.datetime.now(), end=dt.datetime.now() + dt.timedelta(days=1),
                   event=True, expand=True)
    except _not_found_error():
        print(f"找到 {email}，但讀不到對方行事曆（可能未分享給你，或帳號不存在）。")
        sys.exit(1)
    return cal, email


def cmd_list(args):
    p = connect()
    cal, label = _cli_calendar(args, p)
    start = parse_when(args.start)
    end = parse_when(args.end)
    events = cal.search(start=start, end=end, event=True, expand=True)
    print(f"[{label}] {args.start} ~ {args.end}，共 {len(events)} 筆:")
    print(render_grouped(events))


def cmd_agenda(args):
    p = connect()
    cal, label = _cli_calendar(args, p)
    start = dt.datetime.now()
    end = start + dt.timedelta(days=args.days)
    events = cal.search(start=start, end=end, event=True, expand=True)
    print(f"[{label}] 未來 {args.days} 天，共 {len(events)} 筆:")
    print(render_grouped(events))




















# ---------- 聯絡人（從行事曆歷史萃取，供模糊人名查 email） ----------
def collect_contacts(cal, start=None, end=None):
    """掃行事曆事件的與會者/召集人，回 {email: {"name","count","last"}}。
    公司通訊錄需 webmail session 拿不到；跟你開過會的人都在這裡。"""
    start = start or dt.datetime.now() - dt.timedelta(days=365)
    end = end or dt.datetime.now() + dt.timedelta(days=180)
    out = {}
    for ev in cal.search(start=start, end=end, event=True):
        c = ev.icalendar_component
        when = ""
        try:
            when = c.get("dtstart").dt.strftime("%Y-%m-%d")
        except Exception as _e:
            note("有事件的與會者欄位解析失敗，聯絡人清單可能不完整", _e)
        people = []
        a = c.get("attendee")
        if a:
            people += [_addr(x) for x in (a if isinstance(a, list) else [a])]
        if c.get("organizer"):
            people.append(_addr(c.get("organizer")))
        for name, email in people:
            email = email.strip().lower()
            if "@" not in email:
                continue
            rec = out.setdefault(email, {"name": "", "count": 0, "last": ""})
            rec["count"] += 1
            if name and name != email and not rec["name"]:
                rec["name"] = name
            if when > rec["last"]:
                rec["last"] = when
    return out


def collect_meeting_groups(cal, start=None, end=None):
    """把行事曆裡『同標題的會議』聚成候選群組，回 list（依出現次數排序）：
    每個 {title, attendees:[email], names:{email:name}, count, last, organizer}。
    公司通訊錄的部門群組 MCP 拿不到（需 webmail session），這裡改用你自己
    定期會議的與會者名單當群組來源。attendees 取『最近一次出現』那場的名單
    （最貼近現況）；organizer 也併入 attendees。"""
    start = start or dt.datetime.now() - dt.timedelta(days=180)
    end = end or dt.datetime.now() + dt.timedelta(days=90)
    groups = {}
    for ev in cal.search(start=start, end=end, event=True, expand=True):
        c = ev.icalendar_component
        title = str(c.get("summary", "")).strip()
        if not title:
            continue
        when = ""
        try:
            when = c.get("dtstart").dt.strftime("%Y-%m-%d")
        except Exception:
            pass
        people = []
        a = c.get("attendee")
        if a:
            people += [_addr(x) for x in (a if isinstance(a, list) else [a])]
        org = c.get("organizer")
        if org:
            people.append(_addr(org))
        rec = groups.setdefault(title, {"title": title, "count": 0, "last": "",
                                        "attendees": [], "names": {},
                                        "organizer": ""})
        rec["count"] += 1
        if when >= rec["last"]:  # 最近一次出現的名單覆蓋（roster 取最新）
            rec["last"] = when
            seen, atts, names = set(), [], {}
            for name, email in people:
                email = email.strip().lower()
                if "@" not in email or email in seen:
                    continue
                seen.add(email)
                atts.append(email)
                if name and name != email:
                    names[email] = name
            rec["attendees"] = atts
            rec["names"] = names
            rec["organizer"] = _addr(org)[0] if org else ""
    return sorted(groups.values(), key=lambda r: (-r["count"], r["title"]))


def match_groups(groups, query):
    """把（模糊的）群組/會議名對應到 collect_meeting_groups 的候選。
    正規化去掉空白/底線/連字號後做子字串比對（如 'team_a1' 命中 'TEAM_A1 Standup'）。"""
    def norm(s):
        return re.sub(r"[\s_\-]+", "", (s or "").lower())
    q = norm(query)
    if not q:
        return []
    hit = [r for r in groups if q in norm(r["title"])]
    return sorted(hit, key=lambda r: (-r["count"], r["title"]))


# ---------- 公司通訊錄群組（CardDAV，吃 app-password，免 webmail session） ----------
# 公司公用通訊錄 ID 不寫死在原始碼（避免進版控）；由部署以環境變數 M2K_ADBID 提供，
# 未設定時停用部門群組查詢（find_group 會退回以會議湊名單）。


def _carddav_home(auth=None):
    """回 (session, home_url, host_root)。CardDAV 與 CalDAV 同一把 app-password；
    base 由 M2K_CARDDAV_URL 或從 M2K_URL 的 host 推導（/cgi-bin/carddav），
    通訊錄 home = addressbooks/m<adbid>/（adbid 由 M2K_ADBID 提供，未設則丟 M2KError）。"""
    import requests
    from urllib.parse import urlparse
    url, user, pwd = auth or creds()
    adbid = os.environ.get("M2K_ADBID", "").strip()
    if not adbid:
        raise M2KError("未設定 M2K_ADBID（公司通訊錄 ID），無法讀部門群組；"
                       "請在部署環境設定，或改用 find_person 逐一查人。")
    cbase = os.environ.get("M2K_CARDDAV_URL")
    if cbase:
        cbase = cbase.rstrip("/")
    else:
        host = urlparse(os.environ.get("M2K_URL", DEFAULT_URL)).netloc or "mail.gss.com.tw"
        cbase = f"https://{host}/cgi-bin/carddav"
    host_root = cbase.split("/cgi-bin", 1)[0]
    s = requests.Session()
    s.auth = (user, pwd)
    return s, f"{cbase}/addressbooks/m{adbid}/", host_root


def _carddav_401_is_ours(r, requested) -> bool:
    """CardDAV 的 401 要是 mail 伺服器驗證我們的請求後回的才算帳密被拒。Session.request 預設跟著轉址，
    被導去 SSO 閘門（/oauth2/…）之後的 401 是閘門回的，不能算在使用者頭上（同 _credential_rejected）。
    沒有轉址就一定是我們請求的那個路徑回的；有轉址才比路徑，且兩邊都先解碼——href 含中文、空白或
    小寫 %xx 時，requests 正規化過的最終網址與原字串不會逐字相等。"""
    from urllib.parse import unquote, urlparse
    if r.status_code != 401:
        return False
    if not getattr(r, "history", None):
        return True
    final = unquote(urlparse(str(getattr(r, "url", "") or "")).path)
    return final.startswith(unquote(urlparse(requested).path).rstrip("/"))


def list_directory_groups(auth=None):
    """列公司通訊錄的部門/群組樹，回 list[{name, path, href}]（用 app-password 讀
    CardDAV，不需 webmail session）。name＝群組名、path＝在組織樹的位置（供消歧）。"""
    s, home, _ = _carddav_home(auth)
    body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:">'
            '<d:prop><d:displayname/><d:resourcetype/></d:prop></d:propfind>')
    r = s.request("PROPFIND", home, data=body,
                  headers={"Depth": "1", "Content-Type": "application/xml"}, timeout=30)
    if _carddav_401_is_ours(r, home):
        record_auth_failure(*s.auth, via="carddav")
        raise M2KAuthRejected("讀公司通訊錄失敗（CardDAV 回 401）。" + AUTH_REJECTED_HINT)
    if r.status_code != 207:
        raise M2KError(f"讀公司通訊錄失敗（CardDAV 回 {r.status_code}）。")
    record_auth_ok(*s.auth)
    groups = []
    for resp in re.findall(r"<d:response>(.*?)</d:response>", r.text, re.S):
        href = re.search(r"<d:href>([^<]+)</d:href>", resp)
        nm = re.search(r"<d:displayname>([^<]*)</d:displayname>", resp)
        if not (href and nm and nm.group(1)):
            continue
        label = nm.group(1).strip()
        if label in ("/", "/(/)"):  # 樹根本身跳過
            continue
        name = label.split("(", 1)[0].strip()
        pm = re.search(r"\(([^)]*)\)", label)
        groups.append({"name": name, "path": pm.group(1) if pm else "",
                       "href": href.group(1)})
    return groups


def directory_group_members(href, auth=None):
    """讀某部門/群組集合（href 取自 list_directory_groups）的成員，
    回 [(name, email)]（去重、去掉 vCard 殘留的 CR）。"""
    s, _, host_root = _carddav_home(auth)
    coll = href if href.startswith("http") else host_root + href
    body = ('<?xml version="1.0"?><c:addressbook-query xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:carddav"><d:prop><d:getetag/>'
            '<c:address-data/></d:prop></c:addressbook-query>')
    r = s.request("REPORT", coll, data=body,
                  headers={"Depth": "1", "Content-Type": "application/xml"}, timeout=30)
    if _carddav_401_is_ours(r, coll):
        record_auth_failure(*s.auth, via="carddav")
        raise M2KAuthRejected("讀群組成員失敗（CardDAV 回 401）。" + AUTH_REJECTED_HINT)
    if r.status_code != 207:
        raise M2KError(f"讀群組成員失敗（CardDAV 回 {r.status_code}）。")
    record_auth_ok(*s.auth)
    out, seen = [], set()
    # 逐張 vCard 取 FN + 第一個 EMAIL
    for card in re.split(r"BEGIN:VCARD", r.text)[1:]:
        card = card.replace("&#13;", "").replace("\r", "")
        em = re.search(r"^EMAIL[^:]*:\s*([^\s<]+@[^\s<]+)", card, re.M | re.I)
        if not em:
            continue
        email = em.group(1).strip().lower()
        if email in seen:
            continue
        seen.add(email)
        fn = re.search(r"^FN[^:]*:\s*([^\r\n<]+)", card, re.M | re.I)
        out.append((fn.group(1).strip() if fn else "", email))
    return out


def group_mailbox(group_name, user_email):
    """由部門名推導群組信箱（部門名小寫 @ 使用者網域），如
    'ENG_A1_GRP' → 'eng_a1_grp@<domain>'。Mail2000 的部門群組信箱採此命名。
    只是推導：呼叫端應自行確認是否真的存在（見 find_group 的標註）。"""
    dom = user_email.split("@")[-1] if "@" in (user_email or "") else ""
    if not dom:
        return ""
    return f"{group_name.strip().lower()}@{dom}"


def vet_attendees(attendees, group_paths=None):
    """book/update 前的與會者健檢（純函式）。回 dict：

      invalid : 不是合法 email 形狀的字串——一定是打錯
      covered : [(子層群組信箱, 父層群組信箱)]——兩者同時在名單裡，子層的人會收到多份

    group_paths 是 {群組信箱: 組織樹 path}。

    帳號是否真的存在**不在這裡判斷**：曾經用過「有沒有出現在自己的往來紀錄」當判準，
    但那會自我污染——打錯的位址一旦被加進事件、或邀請信寄出時出現在 To/Cc，
    就同時進了行事曆歷史與信件往來，之後永遠被當成已知。權威答案要問伺服器
    （排程端點查無帳號會回 rspCode -102），見 MCP 層的帳號存在性檢查。
    """
    group_paths = {k.lower(): v for k, v in (group_paths or {}).items()}
    invalid, seen = [], set()
    for a in attendees or []:
        em = (a or "").strip().lower()
        if not em or em in seen:
            continue
        seen.add(em)
        if not _EMAIL_RE.fullmatch(em):
            invalid.append(a.strip())

    # 父子群組信箱並存：父層那封已經涵蓋子層的人，子層再帶一次就是重複
    boxes = [e for e in seen if e in group_paths]
    covered = []
    for child in boxes:
        cpath = (group_paths[child] or "").rstrip("/")
        for parent in boxes:
            if parent == child:
                continue
            ppath = (group_paths[parent] or "").rstrip("/")
            if ppath and cpath.startswith(ppath + "/"):
                covered.append((child, parent))
                break
    return {"invalid": invalid, "covered": sorted(covered)}


def descendant_groups(groups, path):
    """回 path 底下的所有子孫部門（不含自己）。

    path 是組織樹位置，形如 /ROOT/BU/DEPT/SUB，分隔符只有 "/"。
    比對時補上結尾斜線，否則 /A/B 會誤中名字以它開頭的兄弟部門 /A/BX。
    path 為空就回空——那表示呼叫端沒拿到位置資訊，不該把整棵樹當成子孫。
    """
    base = (path or "").rstrip("/")
    if not base:
        return []
    pre = base + "/"
    return [g for g in groups if (g.get("path") or "").startswith(pre)]


def match_directory_groups(groups, query):
    """模糊比對部門/群組名（正規化去空白/底線/連字號做子字串比對）。"""
    def norm(s):
        return re.sub(r"[\s_\-]+", "", (s or "").lower())
    q = norm(query)
    if not q:
        return []
    return [g for g in groups if q in norm(g["name"])]


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

DEFAULT_IMAP_HOST = "mail.gss.com.tw"


def imap_recent_contacts(user, pwd, host=None, per_folder=1500):
    """抓 INBOX＋寄件匣最近 per_folder 封信的 From/To/Cc/Date，
    回 {email: {"name","count","last"}}（與 collect_contacts 同構）。
    設計取捨：Mail2000 的 IMAP SEARCH 沒索引（一次文字搜尋 13~15 秒，
    已實測），所以不按查詢即時搜，改一次抓回本地建池、由呼叫端快取，
    之後模糊比對零成本。應用程式專用密碼可登 IMAP，共用部署免額外設定。"""
    import imaplib
    import email as _email
    import email.utils as _eutils
    from email.header import decode_header

    out = {}
    M = imaplib.IMAP4_SSL(host or os.environ.get("M2K_IMAP_HOST", DEFAULT_IMAP_HOST),
                          993, timeout=30)
    try:
        _imap_login(M, user, pwd)
        folders = ["INBOX"]
        try:
            for b in (M.list()[1] or []):
                s = b.decode("ascii", "replace")
                if "\\Sent" in s:
                    folders.append(s.rsplit('"/"', 1)[-1].strip())
        except Exception as _e:
            note("有信件或資料夾讀取失敗，信件聯絡人池可能不完整", _e)
        for folder in folders:
            try:
                typ, data = M.select(folder, readonly=True)
                total = int(data[0])
                if not total:
                    continue
                rng = f"{max(1, total - per_folder + 1)}:{total}"
                typ, parts = M.fetch(rng, "(BODY.PEEK[HEADER.FIELDS (FROM TO CC DATE)])")
            except Exception as _e:
                note("有信件或資料夾讀取失敗，信件聯絡人池可能不完整", _e)
                continue
            for part in parts or []:
                if not (isinstance(part, tuple) and len(part) > 1):
                    continue
                msg = _email.message_from_bytes(part[1])
                day = ""
                try:
                    # Date 含 8-bit 字元時 get() 回的是 Header 物件，要先轉成字串
                    d = _eutils.parsedate_to_datetime(str(msg.get("Date") or ""))
                    day = d.strftime("%Y-%m-%d")
                except Exception:
                    pass   # Date 只用來排「最近往來」：缺、壞、怪編碼都只少了 last，聯絡人照記
                pairs = _eutils.getaddresses(
                    (msg.get_all("From") or []) + (msg.get_all("To") or [])
                    + (msg.get_all("Cc") or []))
                for nm, em in pairs:
                    em = em.strip().lower()
                    if "@" not in em:
                        continue
                    try:  # =?UTF-8?…?= 顯示名解碼
                        nm = str().join(
                            s.decode(c or "utf-8", "replace") if isinstance(s, bytes) else s
                            for s, c in decode_header(nm))
                    except Exception as _e:
                        note("有信件或資料夾讀取失敗，信件聯絡人池可能不完整", _e)
                    rec = out.setdefault(em, {"name": "", "count": 0, "last": ""})
                    rec["count"] += 1
                    if nm and not rec["name"]:
                        rec["name"] = nm.strip()
                    if day > rec["last"]:
                        rec["last"] = day
    finally:
        try:
            M.logout()
        except Exception as _e:
            note("有信件或資料夾讀取失敗，信件聯絡人池可能不完整", _e)
    return out


def parse_invitation_bytes(raw):
    """純函式：從一封信的原始 bytes 抽出 iMIP 邀請摘要，非 REQUEST 邀請回 None。
    回 {"uid","summary","start","organizer","subject"}，供 list_invitations 用。"""
    import email as _email
    from email.header import decode_header, make_header
    msg = _email.message_from_bytes(raw)
    for part in msg.walk():
        if part.get_content_type() != "text/calendar":
            continue
        try:
            ics = part.get_payload(decode=True).decode(
                part.get_content_charset() or "utf-8", "replace")
        except Exception as _e:
            note("有邀請信內容解析失敗，已跳過", _e)
            continue
        unfolded = ics.replace("\r\n ", "").replace("\n ", "")
        m = re.search(r"^METHOD:(\S+)", unfolded, re.M)
        if not m or m.group(1).strip().upper() != "REQUEST":
            return None  # 回覆/取消等其他 iMIP 不算「待處理邀請」
        info = parse_ics(ics)
        um = re.search(r"^UID:(.+?)\r?$", unfolded, re.M)
        om = re.search(r"^ORGANIZER[^:\r\n]*:(?:mailto:)?(\S+)", unfolded, re.M | re.I)
        try:
            subject = str(make_header(decode_header(msg.get("Subject", ""))))
        except Exception:
            subject = msg.get("Subject", "")
        return {"uid": um.group(1).strip() if um else "",
                "summary": info.get("SUMMARY", ""),
                "start": info.get("start", ""),
                "organizer": om.group(1).strip() if om else "",
                "subject": subject}
    return None


def imap_recent_invitations(user, pwd, host=None, days=14, per_folder=300):
    """掃 INBOX 最近 days 天的信，抽出 iMIP 會議邀請（METHOD:REQUEST）。
    先用 BODYSTRUCTURE 篩出帶 text/calendar 部件的信（不抓內文，省流量），
    只對候選信抓全文解析。回傳 parse_invitation_bytes 結果清單（新→舊）。"""
    import imaplib
    box = imaplib.IMAP4_SSL(host or os.environ.get("M2K_IMAP_HOST", DEFAULT_IMAP_HOST),
                            timeout=30)
    out = []
    try:
        _imap_login(box, user, pwd)
        box.select("INBOX", readonly=True)
        since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = box.search(None, "SINCE", since)
        ids = (data[0] or b"").split()[-per_folder:]
        cand = []
        if ids:
            typ, bs = box.fetch(b",".join(ids), "(BODYSTRUCTURE)")
            for item in bs or []:
                blob = item if isinstance(item, bytes) else b"".join(
                    p for p in item if isinstance(p, bytes))
                m = re.match(rb"(\d+) ", blob)
                if m and b"calendar" in blob.lower():
                    cand.append(m.group(1))
        for mid in reversed(cand):
            typ, msg_data = box.fetch(mid, "(BODY.PEEK[])")
            raw = next((p[1] for p in msg_data if isinstance(p, tuple)), None)
            if not raw:
                continue
            inv = parse_invitation_bytes(raw)
            if inv:
                out.append(inv)
    except Exception as e:
        raise M2KError(f"IMAP 讀取邀請失敗: {e}")
    finally:
        try:
            box.logout()
        except Exception as _e:
            note("有邀請信解析失敗，邀請清單可能不完整", _e)
    return out


def load_directory_file(path):
    """讀通訊錄匯出檔（webmail 匯出的 vCard 或 CSV/TSV），
    回 {email: {"name","count","last"}}（與 collect_contacts 同構，可餵 match_contacts）。
    CSV 不假設欄位順序：逐列抓第一個 email，姓名取最長的非 email 欄位。"""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    out = {}
    if path.lower().endswith((".vcf", ".vcard")) or "BEGIN:VCARD" in text[:300]:
        unfolded = text.replace("\r\n ", "").replace("\n ", "")
        for card in unfolded.split("END:VCARD"):
            em = re.search(r"^EMAIL[^:]*:(\S+)", card, re.M | re.I)
            if not em:
                continue
            fn = re.search(r"^FN[^:]*:(.+)", card, re.M | re.I)
            out[em.group(1).strip().lower()] = {
                "name": fn.group(1).strip() if fn else "", "count": 0, "last": ""}
    else:
        import csv
        lines = text.splitlines()
        delim = "\t" if lines and "\t" in lines[0] else ","
        for row in csv.reader(lines, delimiter=delim):
            em = next((_EMAIL_RE.search(c).group(0) for c in row if _EMAIL_RE.search(c)), None)
            if not em:
                continue  # 表頭或空列
            name = ""
            for c in row:
                c = c.strip()
                if c and "@" not in c and len(c) > len(name):
                    name = c
            out[em.lower()] = {"name": name, "count": 0, "last": ""}
    return out


def match_contacts(contacts, query):
    """模糊比對名字：完整 local-part > 前綴（含底線分段）> 包含 > 顯示名包含。
    回傳 [(score, email, rec)]，分數與出現次數高者在前。
    空白、'.'、'_'、'-' 視為同一種分隔（「Alvin Chen」要能對到 alvin_chen@）。"""
    def norm(s):
        return re.sub(r"[\s._\-]+", "_", s.strip().lower())
    q = norm(query)
    if not q:
        return []
    res = []
    for email, rec in contacts.items():
        local = norm(email.split("@")[0])
        name = norm(rec.get("name") or "")
        if local == q:
            score = 100
        elif local.startswith(q) or any(p.startswith(q) for p in local.split("_")):
            score = 80
        elif q in local:
            score = 60
        elif q in name:
            score = 50
        else:
            continue
        res.append((score, email, rec))
    res.sort(key=lambda t: (-t[0], -t[2]["count"]))
    return res


# ---------- free-busy / 空檔計算 ----------
def parse_freebusy(text):
    """解析 VFREEBUSY 回應中的 FREEBUSY 行（UTC period），
    回傳台北時間 naive (start, end) 清單（依開始時間排序）。"""
    text = text.replace("\r\n ", "").replace("\n ", "")
    out = []
    for line in text.splitlines():
        if not line.startswith("FREEBUSY"):
            continue
        for period in line.split(":", 1)[1].split(","):
            try:
                a, b = period.strip().split("/")
                pair = []
                for v in (a, b):
                    d = dt.datetime.strptime(v, "%Y%m%dT%H%M%SZ")
                    pair.append(d.replace(tzinfo=dt.timezone.utc)
                                 .astimezone(TW_TZ).replace(tzinfo=None))
                out.append((pair[0], pair[1]))
            except ValueError:
                continue  # start/duration 形式或壞行，略過
    return sorted(out)


def busy_from_shared(principal, emails, s, e):
    """從「已分享給你的日曆」讀出這些人的忙碌區間——伺服器不支援 RFC 6638
    排程 free-busy 時的替代做法。回 ({email: [(開始, 結束)]}, missing)：
    **每人各自一份**（共同空檔要指得出誰擋住，合併成一份就分不出來了）、
    missing 為讀不到（未分享/不存在）的 email。
    全天事件視為整天忙碌（例如請假），避免把會排進當天。"""
    by_person, missing = {}, []
    for em in emails or []:
        em = (em or "").strip().lower()
        if not em:
            continue
        try:
            evs = person_calendar(principal, em).search(
                start=s, end=e, event=True, expand=True)
        except Exception:
            missing.append(em)
            continue
        periods = []
        for r in _event_rows(evs):
            a = r["start"]
            b = r["end"] or a
            if r["allday"]:
                a = a.replace(hour=0, minute=0, second=0, microsecond=0)
                b = max(b, a + dt.timedelta(days=1))  # DTEND 為排他日期
            if b > a:
                periods.append((a, b))
        by_person[em] = periods
    return by_person, missing























































def _mk_attendee(email):
    from icalendar.prop import vCalAddress, vText
    a = vCalAddress("mailto:" + email)
    a.params["ROLE"] = vText("REQ-PARTICIPANT")
    a.params["PARTSTAT"] = vText("NEEDS-ACTION")
    a.params["RSVP"] = vText("TRUE")
    return a


def _wall_prop(t):
    """台北牆鐘時間 + TZID 參數的 vDatetime（Mail2000 不吃純 UTC/浮動時間）。"""
    from icalendar.prop import vDatetime, vText
    p = vDatetime(dt.datetime.strptime(_local_wall(t), "%Y%m%dT%H%M%S"))
    p.params["TZID"] = vText(TZID)
    return p


def _apply_changes(ev, title=None, start=None, end=None, location=None,
                   desc=None, add_attendees=None, remove_attendees=None,
                   respond=None, url=None):
    """把欄位變更套到一個 VEVENT component 上（None＝不變）。
    url 另有「給空字串＝移除」的語意，所以用 is not None 判斷。"""
    from icalendar.prop import vText
    if title:
        ev.pop("SUMMARY", None)
        ev.add("SUMMARY", title)
    if location:
        ev.pop("LOCATION", None)
        ev.add("LOCATION", location)
    if desc:
        ev.pop("DESCRIPTION", None)
        ev.add("DESCRIPTION", desc)
    if url is not None:
        ev.pop("URL", None)
        if url:
            ev.add("URL", url)
    if start:
        ev.pop("DTSTART", None)
        ev["DTSTART"] = _wall_prop(start)
    if end:
        ev.pop("DTEND", None)
        ev["DTEND"] = _wall_prop(end)
    if respond:
        email, status = respond
        cur = ev.get("ATTENDEE")
        cur = list(cur) if isinstance(cur, list) else ([cur] if cur else [])
        hit = False
        for a in cur:
            if str(a).split(":")[-1].lower() == email.strip().lower():
                a.params["PARTSTAT"] = vText(status)
                hit = True
        if not hit:
            raise M2KError(f"{email} 不在此會議的與會者名單中，無法回覆出席狀態。")
    if add_attendees or remove_attendees:
        cur = ev.get("ATTENDEE")
        cur = list(cur) if isinstance(cur, list) else ([cur] if cur else [])
        rm = {e.strip().lower() for e in (remove_attendees or [])}
        keep = [a for a in cur if str(a).split(":")[-1].lower() not in rm]
        have = {str(a).split(":")[-1].lower() for a in keep}
        for e in (add_attendees or []):
            e = e.strip()
            if e and e.lower() not in have:
                keep.append(_mk_attendee(e))
                have.add(e.lower())
        ev.pop("ATTENDEE", None)
        for a in keep:
            ev.add("ATTENDEE", a)


def _bump_and_stamp(ev, seq_base=None):
    """SEQUENCE +1（或以 seq_base+1 設定）並更新 DTSTAMP/LAST-MODIFIED。"""
    if seq_base is None:
        try:
            seq_base = int(ev.get("SEQUENCE", 0))
        except Exception:
            seq_base = 0
    ev.pop("SEQUENCE", None)
    ev.add("SEQUENCE", seq_base + 1)
    now = dt.datetime.now(dt.timezone.utc)
    for k in ("DTSTAMP", "LAST-MODIFIED"):
        ev.pop(k, None)
        ev.add(k, now)


def _parse_event_ics(ics_text):
    """讀入事件 ICS，回 (ical, 主 VEVENT)。順帶拿掉 METHOD——
    Mail2000 存的事件常帶 METHOD:REQUEST，但 CalDAV PUT 禁止 METHOD
    （RFC 4791 §4.1），帶著 PUT 回去 SabreDAV 會回 415。"""
    from icalendar import Calendar as _ICal
    ical = _ICal.from_ical(ics_text)
    ical.pop("METHOD", None)
    evs = [c for c in ical.walk("VEVENT")]
    if not evs:
        raise M2KError("這筆事件資料裡沒有 VEVENT，無法修改。")
    # 主 VEVENT＝沒有 RECURRENCE-ID 的那個（可能已有單次例外的 VEVENT 並存）
    master = next((e for e in evs if not e.get("RECURRENCE-ID")), evs[0])
    return ical, master


def _ensure_vtimezone(ical):
    from icalendar import Timezone, TimezoneStandard
    if list(ical.walk("VTIMEZONE")):
        return
    tz = Timezone()
    tz.add("TZID", TZID)
    std = TimezoneStandard()
    std.add("DTSTART", dt.datetime(1970, 1, 1))
    std.add("TZOFFSETFROM", dt.timedelta(hours=8))
    std.add("TZOFFSETTO", dt.timedelta(hours=8))
    std.add("TZNAME", "CST")
    tz.add_component(std)
    ical.add_component(tz)


def update_event_ics(ics_text, title=None, start=None, end=None, location=None,
                     desc=None, add_attendees=None, remove_attendees=None,
                     respond=None, rrule=None, reminder=None, url=None):
    """純函式：讀入既有事件的 ICS，套用指定變更後回傳新 ICS 文字（None＝不變）。
    respond=(email, PARTSTAT)：把該與會者的出席狀態改為 ACCEPTED/DECLINED/TENTATIVE。
    rrule：None＝不變；""＝移除重複規則；'FREQ=…'＝改寫重複規則。
    url：None＝不變；""＝移除會議連結；其他＝改寫（沒有就新增）。
    reminder：None＝不變；0＝移除所有提醒；N＝改為開始前 N 分鐘 DISPLAY 提醒。
    只動有給的欄位，其餘屬性（VALARM、X-…）原樣保留；
    SEQUENCE +1、更新 DTSTAMP/LAST-MODIFIED。"""
    ical, ev = _parse_event_ics(ics_text)
    _apply_changes(ev, title, start, end, location, desc,
                   add_attendees, remove_attendees, respond, url)
    if rrule is not None:
        from icalendar.prop import vRecur
        ev.pop("RRULE", None)
        if rrule:
            ev.add("RRULE", vRecur.from_ical(rrule))
    if reminder is not None:
        mins = int(reminder)
        if mins < 0:
            raise M2KError("reminder_minutes 不可為負數（0＝移除提醒）。")
        for al in [c for c in ev.subcomponents if getattr(c, "name", "") == "VALARM"]:
            ev.subcomponents.remove(al)
        if mins > 0:
            from icalendar import Alarm
            al = Alarm()
            al.add("ACTION", "DISPLAY")
            al.add("DESCRIPTION", str(ev.get("SUMMARY", "提醒")))
            al.add("TRIGGER", dt.timedelta(minutes=-mins))
            ev.add_component(al)
    if start or end:
        _ensure_vtimezone(ical)
    _bump_and_stamp(ev)
    return ical.to_ical().decode("utf-8")


def imip_ics(ics_text, method):
    """純函式：把事件 ICS 轉成 iMIP 邀請內容——設 VCALENDAR 的 METHOD
    （邀請/更新＝REQUEST、取消＝CANCEL；CANCEL 會在 VEVENT 加 STATUS:CANCELLED）。"""
    method = method.upper()
    lines = [l for l in ics_text.replace("\r\n", "\n").split("\n")
             if l and not l.startswith("METHOD:")
             and not (method == "CANCEL" and l.startswith("STATUS:"))]
    out = []
    for l in lines:
        out.append(l)
        if l.startswith("VERSION:"):
            out.append("METHOD:" + method)
        if method == "CANCEL" and l == "BEGIN:VEVENT":
            out.append("STATUS:CANCELLED")
    return "\r\n".join(out) + "\r\n"


def send_invite(user, pwd, to, subject, body, ics_text, host=None):
    """用使用者自己的 SMTP 身分寄 iMIP 會議邀請/更新/取消信（RFC 6047）。
    Mail2000 SMTP 465/SSL 吃應用程式專用密碼（已實測）。回收件人數。"""
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.utils import formatdate
    to = [t.strip() for t in to if t.strip()]
    if not to:
        return 0
    m = re.search(r"^METHOD:(\S+)", ics_text, re.M)
    method = m.group(1) if m else "REQUEST"
    msg = MIMEMultipart("alternative")
    msg["From"] = user
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)   # RFC 5322 必備；缺了容易被當垃圾信
    msg.attach(MIMEText(body, "plain", "utf-8"))
    msg.attach(MIMEText(ics_text, f"calendar; method={method}", "utf-8"))
    s = smtplib.SMTP_SSL(host or os.environ.get("M2K_SMTP_HOST", DEFAULT_IMAP_HOST),
                         465, timeout=20)
    try:
        s.login(user, pwd)
        s.sendmail(user, to, msg.as_string())
    finally:
        try:
            s.quit()
        except Exception:
            pass   # 信已經寄出才會走到這；真正寄失敗是 sendmail 丟例外，呼叫端會回報
    return len(to)


def find_event_by_uid(cal, uid):
    """依 UID 取回既有事件（uid 見 agenda/list 輸出的 id: 欄位）。
    只有「真的沒有」才說找不到、也不重試；連線、權限等錯誤照實說原因（以前一律說找不到，
    使用者會去懷疑 id，而不是網路或帳密）。"""
    def get():
        try:
            return cal.event_by_uid(uid)
        except _not_found_error():
            return None
    try:
        ev = retry_read(get, what=f"event_by_uid {uid}")
    except Exception as err:
        raise M2KError(f"讀取 id 為 {uid} 的事件失敗（{type(err).__name__}: {err}）") from err
    if ev is None:
        raise M2KNotFound(f"找不到 id 為 {uid} 的事件。請先用 agenda/list 查出正確的 id。")
    return ev


def search_events(cal, **kw):
    """cal.search 的重試版（查詢是冪等的，值得重試一次網路抖動）。"""
    return retry_read(lambda: cal.search(**kw), what="search")


def put_and_verify(cal, ics, uid, auth=None, put_url=None, expect_seq=None):
    """PUT 事件到日曆 collection 並 GET 驗證，CLI 與 MCP 共用。
    put_url 未給時為新建（collection + uid.ics）；更新既有事件時
    傳入該事件自己的 URL（server 端 href 不一定等於 uid.ics），並帶
    expect_seq＝新 ICS 的 SEQUENCE——僅驗 uid 會被舊版本騙過（更新被
    拒時 GET 回的舊資料一樣含 uid），必須比對 SEQUENCE 才知道有生效。

    直接 PUT（不走 caldav 套件的條件式 PUT / If-None-Match，那會讓部分
    Mail2000/SabreDAV 後端回 500）。Mail2000 的 PUT 也可能回 500（存檔後的
    通知步驟出錯）但事件其實已寫入，因此不看 PUT status，以 GET 驗證為準。
    回傳 (put_status, parse_ics 結果)；驗證失敗丟 M2KError。"""
    import requests
    url, user, pwd = auth or creds()
    if not put_url:
        coll = str(cal.url)
        if not coll.endswith("/"):
            coll += "/"
        put_url = coll + uid + ".ics"
    r = requests.put(
        put_url, data=ics.encode("utf-8"),
        headers={"Content-Type": "text/calendar; charset=utf-8"},
        auth=(user, pwd), timeout=30,
    )
    g = requests.get(put_url, auth=(user, pwd), timeout=30)
    if not (g.status_code == 200 and uid in g.text):
        msg = f"建立失敗：PUT HTTP {r.status_code}、驗證 GET HTTP {g.status_code}"
        if r.text:
            msg += "\n伺服器回應：" + r.text[:500]
        raise M2KError(msg)
    info = parse_ics(g.text)
    if expect_seq is not None and info.get("SEQUENCE") != expect_seq:
        msg = (f"更新未生效：伺服器拒絕了這次 PUT（HTTP {r.status_code}），"
               f"行事曆上仍是舊版本（SEQUENCE {info.get('SEQUENCE')}，預期 {expect_seq}）。")
        if r.text:
            msg += "\n伺服器回應：" + r.text[:500]
        raise M2KError(msg)
    return r.status_code, info


def cmd_diag(args):
    """診斷：印出日曆 collection 網址、你的權限、支援的元件、PUT 測試。"""
    import requests
    p = connect()
    cal = pick_calendar(p, args.calendar)
    url, user, pwd = creds()
    coll = str(cal.url)
    print("日曆 collection:", coll)
    body = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            '<d:current-user-privilege-set/><c:supported-calendar-component-set/>'
            '<d:resourcetype/><d:owner/></d:prop></d:propfind>')
    r = requests.request("PROPFIND", coll, data=body,
                         headers={"Depth": "0", "Content-Type": "application/xml"},
                         auth=(user, pwd), timeout=30)
    print("PROPFIND", r.status_code)
    print(r.text[:2000])
    # OPTIONS：看這個 collection 允許哪些方法
    ro = requests.options(coll, auth=(user, pwd), timeout=30)
    print("\nOPTIONS", ro.status_code, "Allow:", ro.headers.get("Allow"))
    print("DAV:", ro.headers.get("DAV"))


def cmd_raw(args):
    """印出一筆現有事件的原始 ICS（用來對照 Mail2000 接受的格式）。"""
    p = connect()
    cal = pick_calendar(p, args.calendar)
    start = dt.datetime.now()
    end = start + dt.timedelta(days=args.days)
    events = cal.search(start=start, end=end, event=True)
    if not events:
        print("這段期間找不到事件，試試加大 --days。")
        return
    print("=== 第一筆事件原始 ICS ===")
    print(events[0].data)


def cmd_book(args):
    p = connect()
    cal = pick_calendar(p, args.calendar)
    start = parse_when(args.start)
    end = parse_when(args.end) if args.end else start + dt.timedelta(hours=1)
    url, user, pwd = creds()
    uid = str(uuid.uuid4())
    ics = build_ics(args.title, start, end, args.location, args.desc,
                    attendees=args.attendee, organizer=user, uid=uid)
    try:
        put_status, info = put_and_verify(cal, ics, uid)
    except M2KError as e:
        print(e)
        print("\n--- 送出的 ICS ---\n" + ics)
        sys.exit(1)

    if put_status not in (200, 201, 204):
        print(f"（伺服器 PUT 回 {put_status}，但已驗證事件確實建立）")
    print("已建立並驗證：")
    print(f"  標題: {info.get('SUMMARY', args.title)}")
    print(f"  時間: {info.get('start','?')}  →  {info.get('end','?')}")
    if info.get("location"):
        print(f"  地點: {info['location']}")
    if info.get("attendees"):
        print("  與會者: " + ", ".join(info["attendees"]))
        print("  (提醒：此站台無 CalDAV 排程，系統不會自動寄邀請信；"
              "與會者只記錄在事件中)")


def main():
    use_site_timezone()
    ap = argparse.ArgumentParser(description="Mail2000 (m2k) 行事曆 CLI — 走 CalDAV")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("cals", help="列出日曆").set_defaults(func=cmd_cals)

    pa = sub.add_parser("agenda", help="未來 N 天的會議")
    pa.add_argument("--days", type=int, default=7)
    pa.add_argument("--calendar")
    pa.add_argument("--person", help="查同事分享給你的行事曆（模糊名字或完整 email）")
    pa.set_defaults(func=cmd_agenda)

    pbd = sub.add_parser("board", help="產生看板樣式 HTML（每天一欄）並開啟")
    pbd.add_argument("--days", type=int, default=7)
    pbd.add_argument("--out", default="m2k-board.html", help="輸出 HTML 檔名")
    pbd.add_argument("--no-open", action="store_true", help="只產生檔案、不自動開瀏覽器")
    pbd.add_argument("--calendar")
    pbd.set_defaults(func=cmd_board)

    pd = sub.add_parser("diag", help="診斷寫入權限與 collection（除錯用）")
    pd.add_argument("--calendar")
    pd.set_defaults(func=cmd_diag)

    pr = sub.add_parser("raw", help="印出一筆現有事件的原始 ICS（除錯用）")
    pr.add_argument("--days", type=int, default=30)
    pr.add_argument("--calendar")
    pr.set_defaults(func=cmd_raw)

    pl = sub.add_parser("list", help="指定期間的會議")
    pl.add_argument("--start", required=True)
    pl.add_argument("--end", required=True)
    pl.add_argument("--calendar")
    pl.add_argument("--person", help="查同事分享給你的行事曆（模糊名字或完整 email）")
    pl.set_defaults(func=cmd_list)

    pb = sub.add_parser("book", help="建立 / 預約會議")
    pb.add_argument("--title", required=True)
    pb.add_argument("--start", required=True)
    pb.add_argument("--end")
    pb.add_argument("--location")
    pb.add_argument("--desc")
    pb.add_argument("--attendee", action="append",
                    help="與會者 email，可重複使用加多人 (e.g. --attendee a@x --attendee b@x)")
    pb.add_argument("--calendar")
    pb.set_defaults(func=cmd_book)

    args = ap.parse_args()
    load_dotenv()  # 若同目錄有 .env 會自動載入
    try:
        args.func(args)
    except M2KError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
