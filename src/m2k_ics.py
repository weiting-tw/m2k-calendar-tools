"""iCalendar（ICS）的產生與解析、時間字串解析、重複規則組字。純函式，不連網路。"""

import datetime as dt
import re
import uuid
from m2k_core import M2KError, TW_TZ


# ---------- 時間解析 ----------
def parse_when(s):
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise M2KError(f"時間格式看不懂: {s} (請用 'YYYY-MM-DD HH:MM' 或 'YYYY-MM-DD')")


def _fmt_dt_line(line):
    """把 DTSTART/DTEND 那行轉成易讀時間；UTC(Z) 會換算台北。"""
    val = line.split(":", 1)[1].strip()
    z = val.endswith("Z")
    v = val[:-1] if z else val
    try:
        d = dt.datetime.strptime(v, "%Y%m%dT%H%M%S")
    except ValueError:
        try:
            return dt.datetime.strptime(v, "%Y%m%d").strftime("%Y-%m-%d (全天)")
        except ValueError:
            return val
    if z:
        d = d.replace(tzinfo=dt.timezone.utc).astimezone(TW_TZ)
    return d.strftime("%Y-%m-%d %H:%M")


def _ical_unescape(text):
    """RFC 5545 TEXT 反跳脫（\\n → 換行、\\, \\; \\\\ → 原字元），
    與 _ical_escape 成對；不做的話回報給使用者的標題會帶字面 \\,。"""
    out, i = [], 0
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            if n in "nN":
                out.append("\n")
                i += 2
                continue
            if n in "\\,;":
                out.append(n)
                i += 2
                continue
        out.append(c)
        i += 1
    return "".join(out)


def parse_ics(text):
    """從 ICS 抽出 SUMMARY / 時間 / 地點 / 與會者（驗證用）。"""
    text = text.replace("\r\n ", "").replace("\n ", "")  # unfold
    out = {"attendees": []}
    for line in text.splitlines():
        if line.startswith("SUMMARY:"):
            out["SUMMARY"] = _ical_unescape(line[8:].strip())
        elif line.startswith("LOCATION:"):
            out["location"] = _ical_unescape(line[9:].strip())
        elif line.startswith("DTSTART"):
            out["start"] = _fmt_dt_line(line)
        elif line.startswith("DTEND"):
            out["end"] = _fmt_dt_line(line)
        elif line.startswith("ATTENDEE"):
            m = re.search(r"mailto:([^\s;>]+)", line)
            if m:
                out["attendees"].append(m.group(1))
        elif line.startswith("SEQUENCE:"):
            try:
                out["SEQUENCE"] = int(line[9:].strip())
            except ValueError:
                pass
    return out


TZID = "Asia/Taipei"  # 站台在台灣


def _zulu(t):
    """UTC 時間戳 (YYYYMMDDTHHMMSSZ)，給 DTSTAMP/CREATED 等用。"""
    if t.tzinfo is None:
        t = t.astimezone()
    return t.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _local_wall(t):
    """台北本地牆鐘時間 (YYYYMMDDTHHMMSS)，配合 TZID 使用。date 視為當日 00:00。"""
    if not isinstance(t, dt.datetime):
        t = dt.datetime(t.year, t.month, t.day)
    tw = dt.timezone(dt.timedelta(hours=8))
    if t.tzinfo is not None:
        t = t.astimezone(tw)
    return t.strftime("%Y%m%dT%H%M%S")


def _ical_escape(text):
    """RFC 5545 3.3.11 TEXT 跳脫：反斜線、分號、逗號、換行（→ 字面 \\n）。
    直接塞原始 \\n 會讓 Mail2000/SabreDAV 解析失敗回 415。"""
    return (str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n"))


def _line_safe(text):
    """非 TEXT 值（CAL-ADDRESS、UID、RRULE 等）不能用反斜線跳脫，
    直接剔除 CR/LF 防止換行注入弄壞 iCal 結構。"""
    return str(text).replace("\r", "").replace("\n", "")


def _fold(line):
    """RFC 5545 3.1 折行：實體行超過 75 octets 以 CRLF+空格續行。
    以 UTF-8 位元組計，且不能切在多位元組字元中間。"""
    raw = line.encode("utf-8")
    out = []
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # 避開 UTF-8 續位元組
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return out


def build_ics(title, start, end, location="", desc="", attendees=None,
              organizer="", uid=None, stamp=None, rrule="", reminder_minutes=0,
              all_day=False, url=""):
    """組出 iCalendar 字串，格式對齊 Mail2000（帶 VTIMEZONE + TZID，
    Mail2000/SabreDAV 後端不吃純 UTC/浮動時間，會回 500）。純函式，方便測試。
    rrule：RRULE 內容（如 'FREQ=WEEKLY;UNTIL=...'）；reminder_minutes：開始前 N 分鐘 VALARM；
    all_day：全天事件（VALUE=DATE；DTEND 依規範為排他日期，end 落在同日或更早時自動補隔天）。"""
    uid = _line_safe(uid or str(uuid.uuid4()))
    stamp = stamp or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if all_day:
        sd = start.date() if isinstance(start, dt.datetime) else start
        ed = end.date() if isinstance(end, dt.datetime) else end
        if ed <= sd:
            ed = sd + dt.timedelta(days=1)
        dt_lines = [f"DTSTART;VALUE=DATE:{sd:%Y%m%d}",
                    f"DTEND;VALUE=DATE:{ed:%Y%m%d}"]
    else:
        dt_lines = [f"DTSTART;TZID={TZID}:{_local_wall(start)}",
                    f"DTEND;TZID={TZID}:{_local_wall(end)}"]
    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//m2kcal//CalDAV CLI//EN",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        "BEGIN:VTIMEZONE",
        f"TZID:{TZID}",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0800",
        "TZOFFSETTO:+0800",
        "TZNAME:CST",
        "END:STANDARD",
        "END:VTIMEZONE",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"CREATED:{stamp}",
        f"LAST-MODIFIED:{stamp}",
        "SEQUENCE:0",
        *dt_lines,
        f"SUMMARY:{_ical_escape(title)}",
    ]
    if rrule:
        lines.append(f"RRULE:{_line_safe(rrule)}")
    if organizer:
        lines.append(f"ORGANIZER:mailto:{_line_safe(organizer)}")
    if location:
        lines.append(f"LOCATION:{_ical_escape(location)}")
    if desc:
        lines.append(f"DESCRIPTION:{_ical_escape(desc)}")
    # 會議連結放 URL 屬性，多數客戶端會渲染成「加入會議」而不是把整串網址
    # 攤在描述裡。網址本身不做 iCal 逸出（; , 在 URL 裡是合法字元），只擋換行。
    if url:
        lines.append(f"URL:{_line_safe(url)}")
    # 與會者：此站台 CalDAV 無排程 (schedule-outbox 404)，ATTENDEE 只記錄、不會自動寄邀請。
    if attendees:
        for a in attendees:
            email = _line_safe(a).strip()
            lines.append(
                f"ATTENDEE;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{email}"
            )
    if reminder_minutes:
        lines += ["BEGIN:VALARM", f"TRIGGER:-PT{int(reminder_minutes)}M",
                  "ACTION:DISPLAY", f"DESCRIPTION:{_ical_escape(title)}", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(fl for ln in lines for fl in _fold(ln)) + "\r\n"


_BYDAY_TOKEN = re.compile(r"^(-?[1-4])?(MO|TU|WE|TH|FR|SA|SU)$")


def compose_rrule(repeat, until=None, byday=None, interval=0):
    """組 RRULE 字串並驗證輸入（book / update 共用）。
    repeat：daily / weekly / monthly；until：datetime（含當日結束）；
    byday：['TU','TH']（weekly）或 ['3FR']（monthly 第 3 個週五，可帶 -1 表最後一個）；
    interval：每 N 個頻率單位（0/1＝每次）。輸入不合法丟 M2KError。"""
    freq = {"daily": "DAILY", "weekly": "WEEKLY",
            "monthly": "MONTHLY"}.get((repeat or "").strip().lower())
    if not freq:
        raise M2KError("repeat 需為 daily / weekly / monthly。")
    parts = [f"FREQ={freq}"]
    try:
        iv = int(interval or 0)
    except (TypeError, ValueError):
        raise M2KError(f"interval 需為整數: {interval}")
    if iv < 0:
        raise M2KError("interval 不可為負數。")
    if iv > 1:
        parts.append(f"INTERVAL={iv}")
    days = []
    for d in (byday or []):
        tok = str(d).strip().upper()
        if not _BYDAY_TOKEN.match(tok):
            raise M2KError(f"byday 看不懂: {d}"
                           "（用 MO/TU/WE/TH/FR/SA/SU；monthly 可加序數如 3FR、-1MO）")
        days.append(tok)
    if days:
        if freq == "DAILY":
            raise M2KError("byday 只能搭配 weekly / monthly。")
        if freq == "WEEKLY" and any(len(t) > 2 for t in days):
            raise M2KError("weekly 的 byday 不能帶序數（序數如 3FR 是 monthly 用法）。")
        parts.append("BYDAY=" + ",".join(days))
    if until:
        parts.append("UNTIL=" + _zulu(until))
    return ";".join(parts)
