#!/usr/bin/env python3
"""無人值守重拿共用 SSO 閘門通行證。預設（totp 模式）密碼＋TOTP 一次性驗證碼都自動帶，不需要人核准；
另有 passkey（軟體通行金鑰，不要密碼也不用人核准），以及 approval／passwordless 兩種要人在手機核准數字的模式，見下面「四種模式」。

**這是刻意的風險取捨，不是預設路徑**：密碼與 MFA 金鑰放在同一處，等於把帳號的第二因素繞過；
只有在部署方（oauth2-proxy／Entra SSO）不支援 offline_access 或其他可自動化授權方式、確定要接受
這個風險時才做。一般情況請用 renew_gate_cookie.py（人工核准或手動輸入代碼）。

設計成跑在獨立的 sidecar 容器裡（Dockerfile 見 docker/renew/），與對外服務的 m2k-calendar
主容器分開：只有這個容器拿得到解密金鑰（M2K_RENEW_KEY），加密檔（M2K_SECRET_FILE）放在
它專屬的 volume，不進 /data；只有通行證本身（換到的結果）寫進共用的 /data/gate-cookie。
這樣即使主服務或其對外路徑被打穿，攻擊者也只能看到共用通行證，看不到帳密或 TOTP 金鑰。

絕不印出密碼、TOTP 金鑰、算出的驗證碼、Cookie 內容；日誌只留時間、階段、分類後的失敗原因
（m2k-auto-renew-ok / m2k-auto-renew-fail stage=... reason=...），供 `docker logs` 監看。

像憑證 renew 一樣，只在「快到期」時才去登入：每次登入成功都把通行證的到期時間記下來（M2K_EXPIRY_FILE），
之後每個檢查週期只比對時間——離到期還遠就什麼都不做；進入到期前 M2K_RENEW_MARGIN_HOURS 才登入換新的，
所以舊的在真的失效前就已經被取代，不會有空窗。另外每次也會打一次 /oauth2/auth 確認現有通行證還認
（只是 HTTP GET，不涉及登入）；記錄的到期時間不準、或通行證被提前撤銷時，靠這一步補救。
這樣真正會觸發自動化登入的頻率貼著通行證的 7 天效期，而不是不管有沒有必要固定排程硬重拿——
後者等於白白增加短時間重複自動化登入的次數，而這正是 Entra ID Protection 判斷風險登入的訊號之一。

四種模式（M2K_RENEW_MODE，預設 totp；totp 的登入流程沒變，但失敗保護是新的，見後面一段）：
  totp      封存檔裡有密碼＋TOTP 金鑰，全程無人值守（上面那段的取捨）。
  passkey   封存檔放帳號與一把軟體通行金鑰（register_gate_passkey.py 在你的電腦上用 Chromium 虛擬 authenticator
            註冊、匯出私鑰後加密封存）：登入時容器把同一把金鑰載入自己的虛擬 authenticator，由它簽署 Entra 的
            挑戰，所以**沒有密碼、沒有 TOTP、不用手機核准，全程無人**，密碼到期改密碼也不用重封。登入後把前進的
            簽章計數封回去（寫不進去只記警告，登入照算成功）。**限制**：誰拿到封存檔加解密金鑰，就等於拿到一個
            完整、獨立的登入方式（不只閘門通行證），所以 M2K_RENEW_KEY 只給這個容器；撤銷方式是到 Microsoft
            安全性資訊頁刪掉那把通行金鑰（之後的登入會失敗，通常是 passkey_not_accepted，照一般失敗連續 3 次
            後暫停；已發出的通行證不會因此失效，要等它自己到期）。整個「讀封存檔→登入→封回計數」用鎖檔
            （<M2K_SECRET_FILE>.lock）同一時間只讓一份在跑，別人正在登入時這一輪回 secret／busy（不計次）。
            不傳預告、不限時段、預設提早 24 小時；Telegram 選填，只用來通知成功／失敗／暫停。
  approval  封存檔只放帳號與密碼，不存 TOTP 金鑰：登入時 Entra 會顯示數字，這支程式把數字、哪個服務
            在要求登入、通行證何時到期用 Telegram 傳給你，你在手機 Authenticator 輸入數字核准。
            Telegram 只出站（Bot 發訊息給你），不接收任何指令。因為要有人在，會限制只在白天時段
            （M2K_RENEW_ACTIVE_HOURS）要求，登入前先傳預告（預告傳不出去就不登入），到期前
            M2K_RENEW_MARGIN_HOURS（approval 預設 48）就開始問。**限制**：bot token 與密碼放在同一個
            容器，兩個一起外洩的人可以自己發起登入，並用同一個 bot 傳出看起來正常的預告與數字；預告
            不是身分證明。核准前請確認：這是通行證快到期的時間點、你剛好在等它；有疑慮就拒絕。
  passwordless  帳號啟用了 Authenticator 的手機登入（輸入 email 後直接出現數字，不問密碼）時用：
            流程與 approval 相同，但連密碼都不存——NAS 上只有帳號（M2K_RENEW_EMAIL，不是機密）與 Telegram
            token，沒有加密封存檔、也不需要 M2K_RENEW_KEY。登入頁若仍要求密碼就以 password_required 失敗
            （帳號沒有啟用無密碼，重試沒有意義，會直接暫停）。**限制更明顯**：email 不是機密，所以只要
            bot token 外洩，攻擊者就能自己發起無密碼登入；你核准的話，他拿到的是完整的 Entra 登入，不只是
            閘門通行證。

四種模式共通的安全閥（對 totp 是新的行為，不是「沒變」）：登入前先把這一次記成一次失敗、成功才歸零，所以
登入途中被砍或重啟也算數；連續失敗 3 次就暫停（次數存在 M2K_EXPIRY_FILE.fails，重啟不歸零；處理好後用
`docker exec <容器> python3 scripts/auto_renew_gate_cookie.py --reset-failures` 解除）、失敗後至少隔
12 小時才再試、偵測到密碼錯誤或仍被要求密碼就立刻暫停。**例外**：還沒走到送出帳密就失敗的（連不上 SSO、
頁面載入逾時，login 階段的 TimeoutError／Error）不計次、也不用等 12 小時，下個檢查週期再試，所以網路中斷
不會讓 totp 部署永久暫停。失敗紀錄寫不進去就不登入（reason=state_unwritable）、內容壞掉視為已暫停。
有設 Telegram 時，失敗、暫停、成功也會通知。另外，日誌 m2k-auto-renew-ok 多了 login_s= 欄位。

環境變數：
  M2K_MAIL_HOST                  webmail 主機名稱（必填）
  M2K_SECRET_FILE                seal_renew_secret.py 產生的 .enc 檔路徑（預設 /secret/renew.enc）
  M2K_RENEW_KEY                  對應的 .key 檔內容（totp／approval／passkey 必填；只給這個容器，不进 /data；passwordless 不需要）
  M2K_GATE_FILE                  要寫入的通行證路徑（預設 /data/gate-cookie）
  M2K_EXPIRY_FILE                記錄通行證到期時間的檔案（預設 /secret/renew-expiry；只有到期 epoch，
                                 不含機密，放在這個容器專屬的 volume，必須可寫）
  M2K_RENEW_MARGIN_HOURS         到期前多久開始換新的（預設 24；要大於檢查間隔，不然可能跨過這個窗口）
  M2K_RENEW_CHECK_INTERVAL_HOURS 多久檢查一次（預設 6；檢查本身不涉及登入，可以設得比較頻繁；有設時段限制時
                                 必須小於時段長度，不然啟動就結束）
  M2K_RENEW_RUN_ONCE             設真值只跑一次就結束（手動測試、或改由外部排程器呼叫這個容器時用）
  M2K_RENEW_MODE                 totp（預設）、passkey、approval 或 passwordless，見上
  M2K_RENEW_EMAIL                passwordless 的登入帳號（只有這個模式用；其他模式的帳號在封存檔裡）
  M2K_TELEGRAM_BOT_TOKEN         Telegram Bot token（approval／passwordless 必填；totp／passkey 選填，只用來通知）
  M2K_TELEGRAM_CHAT_ID           收訊息的 chat id（同上）。先用 --notify-test 確認收得到
  M2K_RENEW_ACTIVE_HOURS         只在這個時段要求登入，格式 09:00-21:00，時區看 TZ（預設 UTC）；
                                 approval／passwordless 預設 09:00-21:00，totp／passkey 預設不限制；設空字串＝不限制
  M2K_RENEW_APPROVAL_TIMEOUT_SECONDS  approval：等你核准的秒數（預設 180；Entra 自己的核准時限
                                 我們沒實測過，請看第一次實機的結果調整）
"""
import os
import re
import sys
from urllib.parse import urlparse
import time
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secret_seal                      # noqa: E402
from atomic_file import atomic_write_backup, cleanup_backup, restore_backup  # noqa: E402
from gate_cookie_lib import VIRTUAL_AUTHENTICATOR, gate_expiry, gate_status, pick_gate  # noqa: E402
from totp import totp as totp_code      # noqa: E402

_TRUE = ("1", "true", "yes", "on")
# cookie 沒帶到期時間（session cookie）時的保守估計：閘門的通行證固定約 7 天。
# 估錯了也不怕：每次檢查都會再問閘門認不認，不認就照樣重拿。
_DEFAULT_LIFETIME_S = 7 * 86400
_MAX_FAILURES = 3            # 連續失敗幾次後暫停；只能用 --reset-failures 解除
_RETRY_GAP_S = 12 * 3600     # 失敗後至少隔多久才再試（approval 模式每次都會讓你的手機跳通知）
_LEAD_S = 60                 # approval：預告訊息到真的開始登入之間，留給你拿手機的秒數
_FATAL_REASONS = ("wrong_password", "password_required")    # 重試只會讓帳號被鎖／頁面一直要密碼，一次就暫停
_ATTENDED = ("approval", "passwordless")    # 要人在手機核准數字的模式：要 Telegram、預告、白天時段
_SERVICE = "m2k-calendar"
_TG = None                   # (bot token, chat id)；main() 依環境變數設定，沒設就不通知
_last_failure = ("", "")     # 最近一次 _fail 的 (stage, reason)，給 main() 判斷要不要立刻暫停


def _log(tag, **fields):
    extra = " ".join(f"{k}={v}" for k, v in fields.items() if v != "")
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {tag}" + (f" {extra}" if extra else ""),
          file=sys.stderr, flush=True)


def _tg_send(token, chat_id, text):
    """傳一則純文字訊息，回 True／False。**絕不記 token，也不記例外內容**：requests 的例外字串會帶出
    整個 URL（URL 裡就有 token），日誌只留例外型別與狀態碼。"""
    import requests
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True}, timeout=15)
    except Exception as e:
        _log("m2k-auto-renew-warn", stage="notify", reason=type(e).__name__)
        return False
    if r.status_code != 200:
        _log("m2k-auto-renew-warn", stage="notify", reason=f"http_{r.status_code}")
        return False
    return True


def _notify(text):
    """有設 Telegram 才傳；回有沒有傳成功（沒設＝False）。"""
    return _tg_send(_TG[0], _TG[1], text) if _TG else False


def _fail(stage, reason, **fields):
    """失敗：寫日誌（只有分類後的原因）、記下來給 main() 判斷、有設 Telegram 就通知。"""
    global _last_failure
    _last_failure = (stage, reason)
    _log("m2k-auto-renew-fail", stage=stage, reason=reason, **fields)
    _notify(f"[{_SERVICE}] 通行證重拿失敗：stage={stage} reason={reason}")


def _remaining_text(expiry):
    if expiry is None:
        return "到期時間不明"
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(expiry))
    hours = (expiry - time.time()) / 3600
    return f"約 {hours:.0f} 小時後到期（{when}）" if hours > 0 else f"已於 {when} 到期"


def _heads_up_text(host, expiry):
    return (f"[{_SERVICE}] 即將要求登入核准\n服務：{host} 的 SSO 閘門（通行證自動重拿）\n"
            f"通行證：{_remaining_text(expiry)}\n約 {_LEAD_S} 秒後會再傳一則數字，請拿好手機。\n"
            "只核准「先收到這種預告」之後出現的數字；沒收到預告就跳出的核准請求一律拒絕。")


def _number_text(host, number, timeout):
    return (f"[{_SERVICE}] 請在手機 Authenticator 輸入數字：{number}\n服務：{host} 的 SSO 閘門\n"
            f"要求時間：{time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}\n請在 {timeout:.0f} 秒內輸入，逾時要重新發起")


def _parse_window(text, tzname):
    """'09:00-21:00' → (ZoneInfo, 起始分鐘, 結束分鐘)；格式不對丟 ValueError。不支援跨午夜。"""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", text or "")
    if not m:
        raise ValueError("format")
    h1, m1, h2, m2 = map(int, m.groups())
    if not (0 <= h1 < 24 and 0 <= h2 <= 24 and m1 < 60 and m2 < 60):
        raise ValueError("range")
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if start >= end:
        raise ValueError("order")
    return ZoneInfo(tzname), start, end


def _in_window(now, window):
    tz, start, end = window
    local = datetime.fromtimestamp(now, tz)
    return start <= local.hour * 60 + local.minute < end


def _read_fails(path):
    """(連續失敗次數, 最後一次失敗時間)。檔案不存在或是空的＝沒有紀錄；檔案在但讀不了、內容讀不懂＝視為已暫停——
    寧可停下來讓人看，也不要把壞掉的狀態當成「沒失敗過」而繞過暫停（要解除用 --reset-failures）。"""
    try:
        text = open(path, encoding="utf-8").read().strip()
    except FileNotFoundError:
        return 0, 0.0
    except OSError:
        return _MAX_FAILURES, 0.0
    if not text:
        return 0, 0.0
    try:
        count, last = text.split()
        return int(count), float(last)
    except ValueError:
        return _MAX_FAILURES, 0.0


def _write_fails(path, count, last):
    """原子寫入（先寫暫存檔再 os.replace，磁碟滿或寫到一半失敗時不會把原檔清空）。成功回 True。"""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{count} {last}")
        os.replace(tmp, path)
        return True
    except OSError as e:
        _log("m2k-auto-renew-warn", stage="fails_write", reason=type(e).__name__)
        return False


def _transient(stage, reason):
    """還沒走到送出帳密就失敗：連不上 SSO 頁面、頁面載入逾時（Playwright 的 TimeoutError／Error）。
    這類失敗重試不會讓帳號被鎖，也不是密碼或 MFA 的問題，所以不計入連續失敗、也不必等 12 小時，
    下一個檢查週期再試（跟 1.26.0 的行為一致，網路中斷不會讓 totp 部署永久暫停）。其他一律計次。"""
    # busy：passkey 模式有另一個登入（常駐容器或手動 dry-run）正在跑，這一輪根本沒登入，下個週期再來
    return (stage == "login" and reason in ("TimeoutError", "Error")) or (stage, reason) == ("secret", "busy")


def _err_parts(e):
    """RuntimeError → (stage, reason)。我們自己丟的是兩個短識別字串；其他函式庫丟出來的 RuntimeError
    （參數數量、內容不一定，內容可能帶著網址或頁面文字）一律只留例外型別，不把內容帶進日誌。"""
    a = e.args
    if len(a) == 2 and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_]{1,40}", x) for x in a):
        return a
    return "login", type(e).__name__


def _skip_reason(now, fails, last, window):
    """該換但現在不能問的原因（None＝可以）：已暫停／失敗後還在冷卻／不在允許的時段。"""
    if fails >= _MAX_FAILURES:
        return "paused_after_failures"
    if fails > 0 and now - last < _RETRY_GAP_S:
        return "retry_wait"
    if window and not _in_window(now, window):
        return "outside_active_hours"
    return None


def _gate_status(host, gate):
    """gate_status 的包裝：逾時、連線錯誤回 None，不讓例外把整個 sidecar 弄崩
    （崩了配上 restart policy 會立刻重啟，網路不穩時等於一直重複登入）。"""
    try:
        return gate_status(host, gate)
    except Exception:
        return None


def _click_fast(el, timeout=5000):
    """短逾時點擊；點不到就回 False，不要卡住等滿 Playwright 預設的 30 秒。"""
    try:
        el.click(timeout=timeout)
        return True
    except Exception:
        return False


def _find_otp_entry(page):
    """MFA 畫面可能先給『核准要求』（推播）；要找到切去其他驗證方式的入口。
    各種文字都試一次，抓不到就回 None 讓呼叫端照原畫面找驗證碼輸入框。"""
    for text in ("Use a different verification option", "I can't use my Microsoft Authenticator app right now",
                 "Sign in another way", "使用其他驗證方式", "其他驗證選項", "無法使用 Microsoft Authenticator"):
        el = page.get_by_text(text, exact=False).first
        if el.count() and el.is_visible():
            return el
    return None


def _find_otp_menu_entry(page):
    """上面那個連結點開的常常是驗證方式選單（核准推播／驗證碼／電話…），
    要再點『使用驗證碼』這一項才會真的出現輸入框——只點第一層連結不夠。"""
    for text in ("Use a verification code", "使用驗證碼", "輸入驗證碼"):
        el = page.get_by_text(text, exact=False).first
        if el.count() and el.is_visible():
            return el
    return None


def _otp_input(page):
    for sel in ('input[name="otc"]', 'input[type="tel"]#idTxtBx_SAOTCC_OTC', 'input[autocomplete="one-time-code"]'):
        el = page.query_selector(sel)
        if el and el.is_visible():
            return el
    return None


def _click_if_visible(page, selector, timeout=5000):
    el = page.query_selector(selector)
    if el and el.is_visible():
        return _click_fast(el, timeout=timeout)
    return False


def _submit_otp(page, timeout=8000):
    """驗證碼畫面的送出鈕是 #idSubmit_SAOTCC_Continue（文字 Verify），
    跟登入／密碼畫面共用的 #idSIButton9 是不同顆——實測點 idSIButton9 在這個畫面上
    找不到元素、會一路等到逾時。沒找到才退回試 idSIButton9，以防其他 MFA 方式畫面用那顆。"""
    for selector in ("#idSubmit_SAOTCC_Continue", "#idSIButton9"):
        if page.query_selector(selector):
            page.click(selector, timeout=timeout)
            return
    raise RuntimeError("mfa", "no_otp_submit_button")


def _wrong_password(page):
    """密碼頁的錯誤訊息（選擇器依 Entra 頁面慣例，還沒實機驗證過；抓不到就維持原本的行為）。"""
    el = page.query_selector("#passwordError")
    return bool(el and el.is_visible())


def _visible(page, selector):
    el = page.query_selector(selector)
    return bool(el and el.is_visible())


def _password_field_visible(page):
    return _visible(page, 'input[name="passwd"]')


def _approval_number(page):
    """『核准登入要求』畫面上要在 Authenticator 輸入的數字；沒有就回空字串。
    選擇器與後備做法跟半自動的 renew_gate_cookie.py 一致。"""
    el = page.query_selector("#idRichContext_DisplaySign")
    if el and el.is_visible():
        number = (el.inner_text() or "").strip()
        if number.isdigit():
            return number
    body = page.inner_text("body") or ""
    m = re.search(r"(?m)^\s*(\d{2,3})\s*$", body)
    return m.group(1) if m and re.search(r"Authenticator|驗證", body) else ""


def _signed_in_gate(page, ctx, host):
    """已經回到 host 本身（不在 /oauth2/ 流程中）且拿得到閘門 cookie → (cookie, 到期)；否則 None。"""
    u = urlparse(page.url)
    # 網址要真的是 host（Entra 登入網址的 redirect_uri 參數裡也含有 host，不能用子字串比對）
    if u.hostname == host and not u.path.startswith("/oauth2/"):
        cookies = ctx.cookies()
        gate = pick_gate(cookies, host)
        if gate:
            return gate, gate_expiry(cookies, host)
    return None


def _wait_approval(page, ctx, host, on_number, timeout, passwordless=False):
    """approval 模式：不切去驗證碼，等 Entra 顯示數字 → 交給 on_number（傳 Telegram）→ 等你在手機核准。
    不會去按『重送』，數字變了（Entra 重送）才再傳一次；沒核准就等到逾時為止。"""
    deadline = time.time() + timeout
    seen, pw_seen = "", 0
    while time.time() < deadline:
        try:
            if _wrong_password(page):
                raise RuntimeError("login", "wrong_password")
            if passwordless:
                # 連續兩次都看到密碼欄才算（剛按下一步、換頁瞬間的畫面不算），這個帳號沒有啟用無密碼登入
                pw_seen = pw_seen + 1 if _password_field_visible(page) else 0
                if pw_seen >= 2:
                    raise RuntimeError("login", "password_required")
            # 只在確定是「保持登入？」畫面才按否；數字畫面上若也有 #idBtn_Back（返回），按了會跳回上一步
            if _visible(page, "#KmsiDescription") and _click_if_visible(page, "#idBtn_Back"):
                continue
            number = _approval_number(page)
            if number and number != seen:
                seen = number
                if on_number:
                    on_number(number)
            got = _signed_in_gate(page, ctx, host)
            if got:
                return got
            time.sleep(1)
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError("mfa", type(e).__name__) from e
    raise RuntimeError("mfa", "approval_timeout" if seen else "no_number_shown")


def _wait_passkey(page, ctx, host, timeout):
    """passkey 模式：虛擬 authenticator 會自己回應 Entra 的簽名要求，這裡只負責把畫面往前推到回到 host。
    停在驗證方式選單就點通行金鑰。連續 5 次輪詢（約 5 秒）都看到密碼欄＝Entra 沒有接受這把金鑰（可能被刪、
    被停用，也可能是頁面流程跟我們預期的不同），回報 passkey_not_accepted；剛送出帳號、換頁瞬間的畫面不算。
    不列為致命失敗（不會一次就暫停）：我們從不填密碼，重試不會鎖帳號，照一般失敗最多再試幾次。
    換頁當下讀頁面會丟「Execution context was destroyed」這類暫時性錯誤（實機第一次就遇到），
    連續超過 8 次才當真。"""
    deadline = time.time() + timeout
    pw_seen = errors = 0
    while time.time() < deadline:
        try:
            pw_seen = pw_seen + 1 if _password_field_visible(page) else 0
            if pw_seen >= 5:
                raise RuntimeError("login", "passkey_not_accepted")
            if _visible(page, "#KmsiDescription") and _click_if_visible(page, "#idBtn_Back"):
                continue
            _click_if_visible(page, '[data-value="FidoKey"]')       # 驗證方式選單：選通行金鑰
            got = _signed_in_gate(page, ctx, host)
            if got:
                return got
            errors = 0
        except RuntimeError:
            raise
        except Exception as e:
            errors += 1
            if errors > 8:
                raise RuntimeError("mfa", type(e).__name__) from e
        time.sleep(1)
    raise RuntimeError("mfa", "passkey_timeout")


# 帳號登記了通行金鑰（passkey）後，Entra 對「支援 WebAuthn 的瀏覽器」會把「臉部、指紋、PIN 或安全性金鑰」
# 當預設頁，送出帳號後不給密碼欄；容器裡沒有金鑰裝置，那一頁會永遠停著（容器實測：停在 /bridge/fido）。
# 讓頁面看不到 WebAuthn，Entra 就回到「Enter password」頁（容器實測：密碼欄 input[name=passwd] 出現）。
_NO_WEBAUTHN_JS = "try { delete window.PublicKeyCredential; } catch (e) {}"


def login_once(host, email, password, totp_secret, timeout=120, on_number=None, approval_timeout=180,
               passkey=None, on_passkey=None):
    """headless 走一次完整 SSO 登入。回 (gate cookie 字串, 到期 epoch 或 None)；
    任何一步卡住都丟 RuntimeError(stage, reason)（reason 是分類字串，不含頁面原文）。
    totp_secret 為空＝改等你在手機核准數字，數字交給 on_number（approval）；password 也為空＝無密碼登入，
    完全不處理密碼頁。passkey（封存的軟體通行金鑰）有值＝用虛擬 authenticator 簽名登入，不需要密碼也不需要人；
    on_passkey 會在結束前（成功或失敗都會）收到虛擬 authenticator 裡那把金鑰最新的狀態（簽章計數會前進）。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1000, "height": 760})
        cdp = auth = None              # 設定虛擬 authenticator 前就失敗時，收尾不要再多一行誤導的 NameError
        try:
            if not passkey:
                ctx.add_init_script(_NO_WEBAUTHN_JS)        # 要在開分頁之前設好，之後開的每個頁面都會套用
            page = ctx.new_page()
            if passkey:
                # passkey 模式反過來：要讓頁面看得到 WebAuthn，並掛上只有這一把金鑰的虛擬 authenticator
                cdp = ctx.new_cdp_session(page)
                cdp.send("WebAuthn.enable", {"enableUI": False})
                auth = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": VIRTUAL_AUTHENTICATOR})["authenticatorId"]
                cdp.send("WebAuthn.addCredential", {"authenticatorId": auth, "credential": passkey})
            page.goto(f"https://{host}/cgi-bin/login", wait_until="domcontentloaded", timeout=timeout * 1000)

            box = page.wait_for_selector('input[name="loginfmt"]', timeout=timeout * 1000)
            box.fill(email)
            page.click("#idSIButton9")

            if passkey:
                return _wait_passkey(page, ctx, host, timeout)

            if password:
                try:
                    pwd = page.wait_for_selector('input[name="passwd"]', timeout=15000)
                except Exception:
                    raise RuntimeError("login", "no_password_field")
                pwd.fill(password)
                page.click("#idSIButton9")

            if not totp_secret:
                return _wait_approval(page, ctx, host, on_number, approval_timeout, passwordless=not password)

            deadline = time.time() + timeout
            tried_switch, tried_menu, tried_retry = False, False, False
            while time.time() < deadline:
                try:
                    if _wrong_password(page):
                        raise RuntimeError("login", "wrong_password")
                    if _click_if_visible(page, "#idBtn_Back"):        # 「保持登入？」→ 否
                        continue
                    otp = _otp_input(page)
                    if otp:
                        code = totp_code(totp_secret)
                        otp.fill(code)
                        _submit_otp(page)
                        time.sleep(3)      # 讓頁面有機會換頁；下面用「otp 欄位還在不在」判斷有沒有被拒
                        still = _otp_input(page)
                        if still and not tried_retry:
                            tried_retry = True
                            time.sleep(31)    # 跨到下一個 30 秒窗再試一次，不要用同一組被拒的碼
                            continue
                        if still and tried_retry:
                            raise RuntimeError("mfa", "otp_rejected_twice")
                    elif not tried_switch:
                        # 第一層：從『核准推播』畫面切到驗證方式選單（有時候點了就直接是驗證碼欄位，
                        # 有時候只是打開選單，還要再點一次「使用驗證碼」——下面 tried_menu 處理那一步）
                        tried_switch = True
                        link = _find_otp_entry(page)
                        if link:
                            _click_fast(link)
                            time.sleep(1)
                        continue
                    elif not tried_menu:
                        tried_menu = True
                        link = _find_otp_menu_entry(page)
                        if link:
                            _click_fast(link)
                            time.sleep(1)
                        continue
                    got = _signed_in_gate(page, ctx, host)
                    if got:
                        return got
                    time.sleep(1)
                except RuntimeError:
                    raise
                except Exception as e:
                    # 這段都已經過了密碼頁，任何沒預期到的例外都算 mfa 階段，
                    # 不要讓它逸出去被外層籠統標成 stage=login（之前的 bug，誤導排查方向）
                    raise RuntimeError("mfa", type(e).__name__) from e
            raise RuntimeError("mfa", "timeout")
        finally:
            if passkey and on_passkey and auth:
                try:
                    creds = cdp.send("WebAuthn.getCredentials", {"authenticatorId": auth})["credentials"]
                    now = next((c for c in creds if c.get("credentialId") == passkey.get("credentialId")), None)
                    if now:
                        on_passkey(now)
                    else:
                        _log("m2k-auto-renew-warn", stage="reseal", reason="credential_missing")
                except Exception as e:
                    # 不要讓收尾的錯誤蓋掉真正的失敗原因，但要留一行：計數沒存到，下次登入可能被拒
                    _log("m2k-auto-renew-warn", stage="reseal", reason=type(e).__name__)
            ctx.close()
            browser.close()


def _read_expiry(path):
    try:
        return float(open(path, encoding="utf-8").read().strip())
    except (OSError, ValueError):
        return None


def _write_expiry(path, expiry):
    if expiry is None:
        return
    try:
        with open(path, "w", encoding="utf-8") as f:     # 寫壞了讀回來會是 None → 多換一次，無害
            f.write(str(expiry))
    except OSError as e:
        _log("m2k-auto-renew-warn", stage="expiry_write", reason=type(e).__name__)


def _reseal_passkey(secret_path, key, email, passkey):
    """通行金鑰的簽章計數前進了，就把新狀態封回去：Entra 若會檢查計數必須往前，拿舊計數登入會被拒。
    舊檔留成 .prev，封完讀回來確認解得開、內容一致才丟掉備份；寫不進去只記警告（下次登入再補）。"""
    try:
        atomic_write_backup(secret_path, secret_seal.seal(key, {"email": email, "passkey": passkey}))
    except OSError as e:
        _log("m2k-auto-renew-warn", stage="reseal", reason=type(e).__name__)
        return False
    try:
        same = secret_seal.unseal(key, open(secret_path, "rb").read()).get("passkey") == passkey
    except Exception:
        same = False
    if not same:
        try:
            restore_backup(secret_path)
        except OSError as e:
            _log("m2k-auto-renew-warn", stage="reseal", reason="restore_" + type(e).__name__)
        _log("m2k-auto-renew-warn", stage="reseal", reason="verify_failed")
        return False
    try:
        cleanup_backup(secret_path)
    except OSError:
        pass          # 留著 .prev 無妨（同一把金鑰、600），下次封存會蓋掉
    return True


def _lock_secret(secret_path):
    """passkey 模式：「讀封存檔→登入→封回計數」同一時間只能一份在跑。常駐容器與手動 dry-run 重疊時，
    兩邊會從同一個計數各自往前推、互相蓋掉封存檔（兩邊也共用 .new／.prev 檔名）。
    回檔案描述子（關掉＝放鎖）；別人正拿著鎖就回 None；鎖檔開不了就丟 OSError。"""
    import fcntl
    fd = os.open(secret_path + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def attempt(host, secret_path, key, gate_path, dry_run=False, expiry_path=None,
            mode="totp", approval_timeout=180, email=None):
    lock_fd = None
    if mode == "passkey":
        try:
            lock_fd = _lock_secret(secret_path)
        except OSError as e:
            _fail("secret", type(e).__name__)
            return False
        if lock_fd is None:
            _fail("secret", "busy")
            return False
    try:
        return _attempt(host, secret_path, key, gate_path, dry_run=dry_run, expiry_path=expiry_path,
                        mode=mode, approval_timeout=approval_timeout, email=email)
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


def _attempt(host, secret_path, key, gate_path, dry_run=False, expiry_path=None,
             mode="totp", approval_timeout=180, email=None):
    if mode == "passwordless":
        cred = {"email": email}          # 沒有任何機密，不需要封存檔
    else:
        try:
            blob = open(secret_path, "rb").read()
        except OSError as e:
            _fail("secret", type(e).__name__)
            return False
        try:
            cred = secret_seal.unseal(key, blob)
        except Exception:
            _fail("secret", "unseal_failed")
            return False
        if mode == "passkey":
            if not isinstance(cred.get("passkey"), dict):
                _fail("secret", "no_passkey")
                return False
        elif not cred.get("password"):
            _fail("secret", "no_password")      # 空密碼會被當成無密碼登入亂試，這裡先擋掉
            return False

    totp = cred.get("totp_secret") if mode == "totp" else None
    if mode == "totp" and not totp:
        _fail("secret", "no_totp_secret")
        return False

    def send_number(number):
        if not _notify(_number_text(host, number, approval_timeout)):
            raise RuntimeError("mfa", "number_not_sent")      # 傳不出去你就不可能核准，不用乾等到逾時

    extra = {}
    if mode == "passkey":
        email_kept, before = cred["email"], cred["passkey"]

        def save_passkey(now):
            if now.get("signCount") != before.get("signCount") and not _reseal_passkey(secret_path, key, email_kept, now):
                _notify(f"[{_SERVICE}] 通行金鑰的簽章計數沒有存回封存檔；之後若登入被拒，請重新註冊並封存。")
        extra = {"passkey": before, "on_passkey": save_passkey}

    t0 = time.time()
    try:
        gate, expiry = login_once(host, cred["email"], "" if mode == "passkey" else cred.get("password", ""), totp,
                                  on_number=send_number if mode in _ATTENDED else None,
                                  approval_timeout=approval_timeout, **extra)
    except RuntimeError as e:
        _fail(*_err_parts(e))
        return False
    except Exception as e:
        _fail("login", type(e).__name__)
        return False
    finally:
        cred = None                    # 盡快丟掉明文密碼／TOTP 金鑰的參照
    waited = f"{time.time() - t0:.0f}"

    if expiry is None:
        expiry = time.time() + _DEFAULT_LIFETIME_S
        _log("m2k-auto-renew-warn", stage="expiry", reason="no_expiry_in_cookie")

    st = _gate_status(host, gate)
    if st != 202:
        _fail("verify", "network" if st is None else f"http_{st}")
        return False
    if dry_run:
        _log("m2k-auto-renew-ok", dry_run="1", login_s=waited,
             expiry=time.strftime("%Y-%m-%d %H:%M", time.localtime(expiry)))
        _notify(f"[{_SERVICE}] dry-run 通過（沒有寫入通行證）。通行證效期：{_remaining_text(expiry)}")
        return True

    try:
        atomic_write_backup(gate_path, gate.encode("utf-8"))
    except OSError as e:
        _fail("write", type(e).__name__)
        return False
    try:
        written = open(gate_path, encoding="utf-8").read().strip()
    except OSError as e:
        restored = restore_backup(gate_path)
        _fail("write_verify", type(e).__name__, restored=str(restored))
        return False
    st2 = _gate_status(host, written)
    if st2 is None and written == gate.strip():
        st2 = 202          # 網路剛好不通：登入後的驗證已經過了，這裡只剩「有沒有寫壞」，核對內容就夠
    if st2 != 202:
        restored = restore_backup(gate_path)
        _fail("write_verify", "network" if st2 is None else f"http_{st2}", restored=str(restored))
        return False
    cleanup_backup(gate_path)
    if expiry_path:
        _write_expiry(expiry_path, expiry)
    _log("m2k-auto-renew-ok", login_s=waited,
         expiry=time.strftime("%Y-%m-%d %H:%M", time.localtime(expiry)))
    _notify(f"[{_SERVICE}] 通行證已更新：{_remaining_text(expiry)}")
    return True


def _current_gate_valid(host, gate_path):
    """M2K_GATE_FILE 裡現有的通行證還有效嗎？只打一次 /oauth2/auth 確認（不涉及登入，
    不會觸發 Entra 風險偵測），檔案不存在/讀不了/是空的都當作無效；打不通（網路）則當作有效。"""
    try:
        gate = open(gate_path, encoding="utf-8").read().strip()
    except OSError:
        return False
    if not gate:
        return False
    st = _gate_status(host, gate)
    if st is None:
        # 查不到不等於失效：網路不通時硬去登入只會白白多一筆失敗的登入，先當作還有效，下一輪再查
        _log("m2k-auto-renew-warn", stage="check", reason="network")
        return True
    return st == 202


def _should_renew(host, gate_path, known_expiry, margin_h):
    """兩個訊號任一個成立就該換：①沒記錄、或已進入到期前 margin_h 小時（主動，趕在失效前換）；
    ②現有通行證已經不被閘門認了（保底，不管記錄怎麼說）。"""
    if known_expiry is None or time.time() >= known_expiry - margin_h * 3600:
        return True
    return not _current_gate_valid(host, gate_path)


def main(argv=None):
    global _TG, _last_failure
    import argparse
    ap = argparse.ArgumentParser(description="無人值守重拿共用 SSO 閘門通行證（totp：密碼＋TOTP 自動帶；passkey：軟體通行金鑰；approval：Telegram 傳數字、你在手機核准）")
    ap.add_argument("--dry-run", action="store_true", help="只登入並驗證，不寫 M2K_GATE_FILE（不受時段與失敗次數限制）")
    ap.add_argument("--notify-test", action="store_true", help="只傳一則 Telegram 測試訊息就結束，不登入")
    ap.add_argument("--reset-failures", action="store_true", help="清除連續失敗紀錄（解除暫停）後結束")
    a = ap.parse_args(argv)

    host = os.environ.get("M2K_MAIL_HOST", "")
    key_text = os.environ.get("M2K_RENEW_KEY", "")
    secret_path = os.environ.get("M2K_SECRET_FILE", "/secret/renew.enc")
    gate_path = os.environ.get("M2K_GATE_FILE", "/data/gate-cookie")
    expiry_path = os.environ.get("M2K_EXPIRY_FILE", "/secret/renew-expiry")
    fails_path = expiry_path + ".fails"
    mode = (os.environ.get("M2K_RENEW_MODE", "") or "totp").strip().lower()
    email = os.environ.get("M2K_RENEW_EMAIL", "").strip()
    token = os.environ.get("M2K_TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("M2K_TELEGRAM_CHAT_ID", "").strip()
    _TG = (token, chat_id) if token and chat_id else None

    if a.reset_failures:
        done = _write_fails(fails_path, 0, 0.0)
        print("已清除連續失敗紀錄。" if done else "寫入失敗（原因見上一行日誌），沒有清除。", file=sys.stderr)
        return 0 if done else 1
    if a.notify_test:
        if not _TG:
            sys.exit("需要 M2K_TELEGRAM_BOT_TOKEN 與 M2K_TELEGRAM_CHAT_ID。")
        ok = _notify(f"[{_SERVICE}] 通知測試：收得到這則，就代表 Telegram 設定正確（沒有進行任何登入）。")
        print("已傳出測試訊息。" if ok else "傳送失敗（原因見上一行日誌）。", file=sys.stderr)
        return 0 if ok else 1

    if mode not in ("totp", "passkey", "approval", "passwordless"):
        sys.exit("M2K_RENEW_MODE 只能是 totp、passkey、approval 或 passwordless。")
    if mode in _ATTENDED and not _TG:
        sys.exit("approval／passwordless 模式需要 M2K_TELEGRAM_BOT_TOKEN 與 M2K_TELEGRAM_CHAT_ID（數字只能靠 Telegram 傳給你）。")
    if mode == "passwordless" and not email:
        sys.exit("passwordless 模式需要 M2K_RENEW_EMAIL（登入帳號）。")
    margin_h = float(os.environ.get("M2K_RENEW_MARGIN_HOURS", "") or (48 if mode in _ATTENDED else 24))
    check_interval_h = float(os.environ.get("M2K_RENEW_CHECK_INTERVAL_HOURS", "6") or 6)
    approval_timeout = float(os.environ.get("M2K_RENEW_APPROVAL_TIMEOUT_SECONDS", "") or 180)
    hours = os.environ.get("M2K_RENEW_ACTIVE_HOURS", "09:00-21:00" if mode in _ATTENDED else "").strip()
    try:
        window = _parse_window(hours, os.environ.get("TZ", "") or "UTC") if hours else None
    except Exception:
        sys.exit("M2K_RENEW_ACTIVE_HOURS 格式不對（例如 09:00-21:00，不跨午夜），或 TZ 不是有效的時區名稱。")
    if window and check_interval_h * 60 >= window[2] - window[1]:
        sys.exit("M2K_RENEW_CHECK_INTERVAL_HOURS 要小於 M2K_RENEW_ACTIVE_HOURS 的長度，否則可能一直碰不到允許時段。")
    once = a.dry_run or os.environ.get("M2K_RENEW_RUN_ONCE", "").strip().lower() in _TRUE
    if not host or (mode != "passwordless" and not key_text):
        sys.exit("需要 M2K_MAIL_HOST 與 M2K_RENEW_KEY（passwordless 模式不需要金鑰）。")
    key = None
    if mode != "passwordless":
        try:
            key = secret_seal.key_from_text(key_text)
        except Exception:
            sys.exit("M2K_RENEW_KEY 格式不對（應該是 seal_renew_secret.py 產生的 .key 檔內容）。")

    if not a.dry_run:
        # 到期時間、失敗次數寫不進去，會讓「已換過」「已暫停」都記不住、每個檢查週期都重新登入——啟動時就擋掉
        for path, name in ((expiry_path, "M2K_EXPIRY_FILE"), (fails_path, "M2K_EXPIRY_FILE.fails")):
            try:
                open(path, "a").close()
            except OSError as e:
                sys.exit(f"{name} 不能寫（{type(e).__name__}）：{path}")

    while True:
        fails, last = _read_fails(fails_path)
        known_expiry = _read_expiry(expiry_path)
        sleep_h = check_interval_h
        transient = False
        if not a.dry_run and not _should_renew(host, gate_path, known_expiry, margin_h):
            # 離到期還遠、現有通行證也還認：什麼都不做，不產生任何登入
            _log("m2k-auto-renew-skip", reason="not_due")
            ok = True
        elif (reason := None if a.dry_run else _skip_reason(time.time(), fails, last, window)):
            _log("m2k-auto-renew-skip", reason=reason)
            ok = False
        elif mode in _ATTENDED and not _notify(_heads_up_text(host, known_expiry)):
            # 預告傳不出去＝你收不到數字，這時候登入只會讓手機白跳一則沒人能核准的通知
            _log("m2k-auto-renew-skip", reason="telegram_unreachable")
            ok = False
        else:
            if mode in _ATTENDED:
                time.sleep(_LEAD_S)
            # 先把這一次記成一次失敗再登入，成功才歸零：登入途中行程被砍、容器重啟或丟出沒預期的例外時，
            # 這一次仍然算數，不會因為重啟就繞過暫停與冷卻。記不下來就不登入（記不住上限＝沒有上限）
            if not a.dry_run and not _write_fails(fails_path, fails + 1, time.time()):
                _log("m2k-auto-renew-skip", reason="state_unwritable")
                ok = False
            else:
                _log("m2k-auto-renew-start")
                _last_failure = ("", "")
                ok = attempt(host, secret_path, key, gate_path, dry_run=a.dry_run,
                             expiry_path=None if a.dry_run else expiry_path,
                             mode=mode, approval_timeout=approval_timeout, email=email)
                if not a.dry_run:
                    stage, why = _last_failure
                    transient = not ok and _transient(stage, why)
                    if ok:
                        _write_fails(fails_path, 0, 0.0)
                    elif transient:
                        _write_fails(fails_path, fails, last)           # 沒走到送出帳密：還原，不計次
                    else:
                        fails = _MAX_FAILURES if why in _FATAL_REASONS else fails + 1
                        _write_fails(fails_path, fails, time.time())
                        if fails >= _MAX_FAILURES:
                            _log("m2k-auto-renew-fail-repeated", count=str(fails))
                            _notify(f"[{_SERVICE}] 已暫停自動重拿（連續失敗，或登入被拒）。通行證：{_remaining_text(known_expiry)}。"
                                    "處理好後在容器裡執行 --reset-failures 才會恢復。")
            if not ok and not transient:
                sleep_h = max(sleep_h, _RETRY_GAP_S / 3600)
        if once:
            return 0 if ok else 1
        time.sleep(max(60, sleep_h * 3600))


if __name__ == "__main__":
    sys.exit(main())
