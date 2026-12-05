#!/usr/bin/env python3
"""無人值守重拿共用 SSO 閘門通行證：密碼＋TOTP 一次性驗證碼都自動帶，不需要人核准。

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

環境變數：
  M2K_MAIL_HOST                  webmail 主機名稱（必填）
  M2K_SECRET_FILE                seal_renew_secret.py 產生的 .enc 檔路徑（預設 /secret/renew.enc）
  M2K_RENEW_KEY                  對應的 .key 檔內容（必填；只給這個容器，不进 /data）
  M2K_GATE_FILE                  要寫入的通行證路徑（預設 /data/gate-cookie）
  M2K_EXPIRY_FILE                記錄通行證到期時間的檔案（預設 /secret/renew-expiry；只有到期 epoch，
                                 不含機密，放在這個容器專屬的 volume，必須可寫）
  M2K_RENEW_MARGIN_HOURS         到期前多久開始換新的（預設 24；要大於檢查間隔，不然可能跨過這個窗口）
  M2K_RENEW_CHECK_INTERVAL_HOURS 多久檢查一次（預設 6；檢查本身不涉及登入，可以設得比較頻繁）
  M2K_RENEW_RUN_ONCE             設真值只跑一次就結束（手動測試、或改由外部排程器呼叫這個容器時用）
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secret_seal                      # noqa: E402
from atomic_file import atomic_write_backup, cleanup_backup, restore_backup  # noqa: E402
from gate_cookie_lib import gate_expiry, gate_status, pick_gate  # noqa: E402
from totp import totp as totp_code      # noqa: E402

UA = "Mozilla/5.0 (m2k-calendar)"
_TRUE = ("1", "true", "yes", "on")
# cookie 沒帶到期時間（session cookie）時的保守估計：閘門的通行證固定約 7 天。
# 估錯了也不怕：每次檢查都會再問閘門認不認，不認就照樣重拿。
_DEFAULT_LIFETIME_S = 7 * 86400


def _log(tag, **fields):
    extra = " ".join(f"{k}={v}" for k, v in fields.items() if v != "")
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {tag}" + (f" {extra}" if extra else ""),
          file=sys.stderr, flush=True)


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


def login_once(host, email, password, totp_secret, timeout=120):
    """headless 走一次完整 SSO 登入。回 (gate cookie 字串, 到期 epoch 或 None)；
    任何一步卡住都丟 RuntimeError(stage, reason)（reason 是分類字串，不含頁面原文）。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1000, "height": 760})
        try:
            page = ctx.new_page()
            page.goto(f"https://{host}/cgi-bin/login", wait_until="domcontentloaded", timeout=timeout * 1000)

            box = page.wait_for_selector('input[name="loginfmt"]', timeout=timeout * 1000)
            box.fill(email)
            page.click("#idSIButton9")

            try:
                pwd = page.wait_for_selector('input[name="passwd"]', timeout=15000)
            except Exception:
                raise RuntimeError("login", "no_password_field")
            pwd.fill(password)
            page.click("#idSIButton9")

            deadline = time.time() + timeout
            tried_switch, tried_menu, tried_retry = False, False, False
            while time.time() < deadline:
                try:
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
                    if host in page.url and "/oauth2/" not in page.url:
                        cookies = ctx.cookies()
                        gate = pick_gate(cookies, host)
                        if gate:
                            return gate, gate_expiry(cookies, host)
                    time.sleep(1)
                except RuntimeError:
                    raise
                except Exception as e:
                    # 這段都已經過了密碼頁，任何沒預期到的例外都算 mfa 階段，
                    # 不要讓它逸出去被外層籠統標成 stage=login（之前的 bug，誤導排查方向）
                    raise RuntimeError("mfa", type(e).__name__) from e
            raise RuntimeError("mfa", "timeout")
        finally:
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


def attempt(host, secret_path, key, gate_path, dry_run=False, expiry_path=None):
    try:
        blob = open(secret_path, "rb").read()
    except OSError as e:
        _log("m2k-auto-renew-fail", stage="secret", reason=type(e).__name__)
        return False
    try:
        cred = secret_seal.unseal(key, blob)
    except Exception:
        _log("m2k-auto-renew-fail", stage="secret", reason="unseal_failed")
        return False

    try:
        gate, expiry = login_once(host, cred["email"], cred["password"], cred["totp_secret"])
    except RuntimeError as e:
        _log("m2k-auto-renew-fail", stage=e.args[0], reason=e.args[1])
        return False
    except Exception as e:
        _log("m2k-auto-renew-fail", stage="login", reason=type(e).__name__)
        return False
    finally:
        cred = None                    # 盡快丟掉明文密碼／TOTP 金鑰的參照

    if expiry is None:
        expiry = time.time() + _DEFAULT_LIFETIME_S
        _log("m2k-auto-renew-warn", stage="expiry", reason="no_expiry_in_cookie")

    st = _gate_status(host, gate)
    if st != 202:
        _log("m2k-auto-renew-fail", stage="verify", reason="network" if st is None else f"http_{st}")
        return False
    if dry_run:
        _log("m2k-auto-renew-ok", dry_run="1",
             expiry=time.strftime("%Y-%m-%d %H:%M", time.localtime(expiry)) if expiry else "")
        return True

    try:
        atomic_write_backup(gate_path, gate.encode("utf-8"))
    except OSError as e:
        _log("m2k-auto-renew-fail", stage="write", reason=type(e).__name__)
        return False
    written = open(gate_path, encoding="utf-8").read().strip()
    st2 = _gate_status(host, written)
    if st2 is None and written == gate.strip():
        st2 = 202          # 網路剛好不通：登入後的驗證已經過了，這裡只剩「有沒有寫壞」，核對內容就夠
    if st2 != 202:
        restored = restore_backup(gate_path)
        _log("m2k-auto-renew-fail", stage="write_verify", reason="network" if st2 is None else f"http_{st2}",
             restored=str(restored))
        return False
    cleanup_backup(gate_path)
    if expiry_path:
        _write_expiry(expiry_path, expiry)
    _log("m2k-auto-renew-ok", expiry=time.strftime("%Y-%m-%d %H:%M", time.localtime(expiry)) if expiry else "")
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
    import argparse
    ap = argparse.ArgumentParser(description="無人值守重拿共用 SSO 閘門通行證（密碼＋TOTP 自動帶）")
    ap.add_argument("--dry-run", action="store_true", help="只登入並驗證，不寫 M2K_GATE_FILE")
    a = ap.parse_args(argv)

    host = os.environ.get("M2K_MAIL_HOST", "")
    key_text = os.environ.get("M2K_RENEW_KEY", "")
    secret_path = os.environ.get("M2K_SECRET_FILE", "/secret/renew.enc")
    gate_path = os.environ.get("M2K_GATE_FILE", "/data/gate-cookie")
    expiry_path = os.environ.get("M2K_EXPIRY_FILE", "/secret/renew-expiry")
    margin_h = float(os.environ.get("M2K_RENEW_MARGIN_HOURS", "24") or 24)
    check_interval_h = float(os.environ.get("M2K_RENEW_CHECK_INTERVAL_HOURS", "6") or 6)
    once = a.dry_run or os.environ.get("M2K_RENEW_RUN_ONCE", "").strip().lower() in _TRUE
    if not host or not key_text:
        sys.exit("需要 M2K_MAIL_HOST 與 M2K_RENEW_KEY。")
    try:
        key = secret_seal.key_from_text(key_text)
    except Exception:
        sys.exit("M2K_RENEW_KEY 格式不對（應該是 seal_renew_secret.py 產生的 .key 檔內容）。")

    if not a.dry_run:
        # 到期時間寫不進去，下一輪就會一直當成「沒記錄」而每個檢查週期都重新登入——啟動時就擋掉
        try:
            open(expiry_path, "a").close()
        except OSError as e:
            sys.exit(f"M2K_EXPIRY_FILE 不能寫（{type(e).__name__}）：{expiry_path}")

    fails = 0
    while True:
        if not a.dry_run and not _should_renew(host, gate_path, _read_expiry(expiry_path), margin_h):
            # 離到期還遠、現有通行證也還認：什麼都不做，不產生任何登入
            _log("m2k-auto-renew-skip", reason="not_due")
            ok, fails = True, 0
        else:
            _log("m2k-auto-renew-start")
            ok = attempt(host, secret_path, key, gate_path, dry_run=a.dry_run,
                         expiry_path=None if a.dry_run else expiry_path)
            fails = 0 if ok else fails + 1
            if fails >= 3:
                _log("m2k-auto-renew-fail-repeated", count=str(fails))
        if once:
            return 0 if ok else 1
        time.sleep(max(60, check_interval_h * 3600))


if __name__ == "__main__":
    sys.exit(main())
