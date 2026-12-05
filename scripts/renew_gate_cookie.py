#!/usr/bin/env python3
"""半自動重拿共用 SSO 閘門通行證，並覆寫部署端的 /data/gate-cookie。

為什麼是「半自動」：SSO 登入要在手機 Authenticator 輸入畫面上的數字核准，這一步只能你本人做。
其餘（開瀏覽器、填帳號、顯示數字、取出通行證、驗證、寫進伺服器）都自動。

做法：
  1. 開一個拋棄式的瀏覽器 profile（用完整個刪掉，不留下 SSO 登入狀態），到 webmail 登入入口，被導去 SSO。
  2. 自動填帳號、點下一步，把畫面上的數字印出來；你在手機輸入該數字核准。
     自動化沒抓到畫面元素時，視窗是開著的，直接在視窗裡手動完成即可，腳本會等到回到 webmail。
  3. 取出 _oauth2_proxy* cookie，先打 /oauth2/auth 確認閘門認它（202），不通過就不動伺服器上的舊檔。
  4. 透過 SSH 寫進容器的 /data/gate-cookie（容器使用者、權限 600，先寫暫存檔、核對雜湊再蓋過去），
     從伺服器出口再驗一次，失敗就還原舊檔。通行證只在記憶體傳遞：本機不落檔、不印任何值。

瀏覽器有兩種（--browser）：
  playwright（預設）：在本機開一個有畫面的瀏覽器視窗，你得在那台電腦前面。
  orca：用 Orca 內建瀏覽器開一個「臨時 profile」的分頁，你在 Orca 的畫面（含遠端）裡自己完成登入
        （帳號、數字核准或密碼＋代碼），腳本不碰你的密碼；完成後自動取通行證，並把分頁與臨時 profile 都刪掉。

設定（環境變數或參數；不寫死，這個檔案沒有任何組織專屬的值）：
  M2K_MAIL_HOST     webmail 主機名稱，例如 mail.example.com（--host）
  SMTP_USERNAME     登入 SSO 的帳號 email，用來自動填入（--email）；沒有就在視窗裡自己輸入
  M2K_NAS_SSH       ssh 的參數，例如 "-p 22 user@nas.example"（--ssh）
  M2K_NAS_CONTAINER 容器名稱，預設 m2k-calendar（--container）
  M2K_CHROMIUM      瀏覽器執行檔路徑；沒設就用 playwright install chromium 裝的那個（--chromium）

需要：requests；playwright 模式另需 pip install playwright 與 playwright install chromium（或用 --chromium 指現成的）；
      orca 模式需要 orca CLI。
用法：scripts/renew_gate_cookie.py [--dry-run]    --dry-run 只取得並驗證通行證，不寫伺服器。
"""
import argparse
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

UA = "Mozilla/5.0 (m2k-calendar)"
REMOTE_PATH = "/data/gate-cookie"


def host_matches(domain, host):
    """cookie 的 domain（可能帶前導點）是否涵蓋 host。"""
    d = (domain or "").lstrip(".").lower()
    return bool(d) and (host == d or host.endswith("." + d))


def pick_gate(cookies, host):
    """從瀏覽器 context 的 cookie 清單挑出屬於 host 的 SSO 閘門 cookie，回 'a=1; b=2'（依名稱排序）。
    只收 _oauth2_proxy／_oauth2_proxy_N；_oauth2_proxy_csrf 之類與其他網域的都不要。"""
    from m2kcal import gate_cookie        # 與伺服器讀檔時用同一套格式檢查
    host = host.lower()
    pairs = []
    for c in sorted(cookies, key=lambda c: c["name"]):
        one = f"{c['name']}={c['value']}"
        if host_matches(c.get("domain", ""), host) and gate_cookie(one) == one:   # 逐個驗證：值夾帶分號之類的整個丟掉
            pairs.append(one)
    return "; ".join(pairs)


def gate_expiry(cookies, host):
    """閘門 cookie 中最早的到期時間（epoch 秒）；session cookie（沒有到期）或沒有閘門 cookie 回 None。"""
    from m2kcal import gate_cookie
    host = host.lower()
    exp = [c.get("expires") for c in cookies
           if host_matches(c.get("domain", ""), host) and gate_cookie(f"{c['name']}={c['value']}")]
    exp = [e for e in exp if isinstance(e, (int, float)) and e > 0]
    return int(min(exp)) if exp else None


def gate_status(host, gate):
    """用通行證打 /oauth2/auth：202＝閘門認得、302／401＝不認。"""
    import requests
    r = requests.get(f"https://{host}/oauth2/auth", headers={"Cookie": gate, "User-Agent": UA},
                     allow_redirects=False, timeout=30)
    return r.status_code


def _visible(page, selector):
    el = page.query_selector(selector)
    return el if el and el.is_visible() else None


def _entra_step(page, email, state):
    """在 SSO（Entra）頁面往前推一步並印出數字；找不到元素就算了，使用者可以在視窗裡手動完成。"""
    box = _visible(page, 'input[name="loginfmt"]')
    if box and email and not state["email"]:
        box.fill(email)
        page.click("#idSIButton9")
        state["email"] = True
        return
    el = _visible(page, "#idRichContext_DisplaySign")
    number = el.inner_text().strip() if el else ""
    if not number:
        m = re.search(r"(?m)^\s*(\d{2,3})\s*$", page.inner_text("body") or "")
        number = m.group(1) if m and re.search(r"Authenticator|驗證", page.inner_text("body")) else ""
    if number and number != state["number"]:
        state["number"] = number
        print(f"\n  ▶ 請在手機 Authenticator 輸入數字：{number}\n", flush=True)
    if _visible(page, "#KmsiDescription"):          # 「保持登入？」→ 否：不留長期登入狀態
        page.click("#idBtn_Back")


def acquire(host, email, timeout, chromium=None):
    """開拋棄式瀏覽器、等使用者核准，回 (閘門 cookie, 到期 epoch)。"""
    from playwright.sync_api import sync_playwright
    profile = tempfile.mkdtemp(prefix="m2k-gate-")
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                profile, headless=False, executable_path=chromium or None,
                viewport={"width": 1000, "height": 760})
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(f"https://{host}/cgi-bin/login", wait_until="domcontentloaded")
                print("已開啟瀏覽器，被導去 SSO 登入頁……", flush=True)
                state = {"email": False, "number": ""}
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if page.is_closed():
                        raise SystemExit("瀏覽器視窗被關掉了，已取消。")
                    url = urlparse(page.url)
                    if url.hostname == host and not url.path.startswith("/oauth2/"):
                        cookies = ctx.cookies()
                        gate = pick_gate(cookies, host)
                        if gate:
                            return gate, gate_expiry(cookies, host)
                    try:
                        _entra_step(page, email, state)
                    except Exception:               # 頁面正在換頁時的暫時性錯誤，下一輪再試
                        pass
                    time.sleep(1)
                raise SystemExit(f"等了 {timeout} 秒還沒完成登入，已取消。")
            finally:
                ctx.close()
    finally:
        shutil.rmtree(profile, ignore_errors=True)       # 整個 profile 刪掉，不留 SSO 登入狀態


def _orca(*args, check=True):
    """呼叫 orca CLI（--json），回 result；失敗 check=True 就結束，False 回 {}（收尾用）。"""
    import json
    r = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=90)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        d = {"ok": False, "error": (r.stdout or r.stderr)[:200]}
    if not d.get("ok"):
        if check:
            raise SystemExit(f"orca {' '.join(args[:2])} 失敗：{str(d.get('error'))[:200]}")
        return {}
    return d.get("result") or {}


def acquire_orca(host, timeout):
    """用 Orca 內建瀏覽器（臨時 profile）等使用者在 Orca 的分頁完成登入，回 (閘門 cookie, 到期 epoch)。"""
    prof = _orca("tab", "profile", "create", "--label", f"m2k-gate-{int(time.time())}", "--scope", "isolated")["profile"]["id"]
    page = None
    try:
        page = _orca("tab", "create", "--url", f"https://{host}/cgi-bin/login", "--profile", prof, "--focus")["browserPageId"]
        print("已在 Orca 開啟分頁（臨時 profile）。請在該分頁完成 SSO 登入（帳號、核准或密碼＋代碼）……", flush=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            me = next((t for t in _orca("tab", "list").get("tabs", []) if t.get("browserPageId") == page), None)
            if me is None:
                raise SystemExit("Orca 分頁被關掉了，已取消。")
            u = urlparse(me.get("url", ""))
            if u.hostname == host and not u.path.startswith("/oauth2/"):
                cookies = _orca("cookie", "get", "--page", page).get("cookies", [])
                gate = pick_gate(cookies, host)
                if gate:
                    return gate, gate_expiry(cookies, host)
            time.sleep(2)
        raise SystemExit(f"等了 {timeout} 秒還沒完成登入，已取消。")
    finally:
        if page:
            _orca("tab", "close", "--page", page, check=False)
        _orca("tab", "profile", "delete", "--profile", prof, check=False)     # 臨時 profile 連同 SSO 登入狀態一起刪


_PATH = "export PATH=$PATH:/usr/local/bin:/usr/syno/bin"


def _ssh(ssh_args, remote_cmd, stdin=b""):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *ssh_args, remote_cmd],
                          input=stdin, capture_output=True, timeout=120)


def _remote(path, container, body):
    """遠端指令的共同開頭：PATH、$P＝檔案路徑、$C＝容器名。路徑／容器名一律用變數傳，不拼進 sh -c 的字串。"""
    return f"{_PATH}\nP={shlex.quote(path)}; C={shlex.quote(container)}\n{body}"


def upload(ssh_args, container, data, path=REMOTE_PATH):
    """把 data 寫進容器內 path：容器使用者、600，先寫暫存檔、核對雜湊才蓋過去，舊檔留成 .prev。
    回 (成功?, 說明)。內容只走 ssh 的 stdin，不出現在指令列。"""
    sha = hashlib.sha256(data).hexdigest()
    script = _remote(path, container, (
        "docker exec -i \"$C\" sh -c 'umask 077; cat > \"$0.new\"' \"$P\" || exit 2\n"
        "H=$(docker exec \"$C\" sha256sum \"$P.new\" | cut -d' ' -f1)\n"
        f"if [ \"$H\" != \"{sha}\" ]; then docker exec \"$C\" rm -f \"$P.new\"; echo HASH_MISMATCH; exit 3; fi\n"
        "docker exec \"$C\" sh -c 'if [ -f \"$0\" ]; then cp -p \"$0\" \"$0.prev\"; fi; mv \"$0.new\" \"$0\"' \"$P\" || exit 4\n"
        "echo OK"))
    r = _ssh(ssh_args, script, data)
    out = r.stdout.decode(errors="replace").strip()
    return (r.returncode == 0 and out.endswith("OK")), (out or r.stderr.decode(errors="replace").strip())[-200:]


def remote_status(ssh_args, container, host, path=REMOTE_PATH):
    """從伺服器出口、用檔案裡的通行證打 /oauth2/auth，回狀態碼（只印狀態，不印內容）。"""
    code = (
        "import re, requests\n"
        f"raw = open({path!r}, encoding='utf-8-sig').read()\n"
        "gate = '; '.join(p.strip() for p in raw.split(';') if re.match(r'\\s*_oauth2_proxy(_\\d+)?=', p))\n"
        f"r = requests.get('https://{host}/oauth2/auth', headers={{'Cookie': gate, 'User-Agent': {UA!r}}}, "
        "allow_redirects=False, timeout=30)\n"
        "print('GATE_STATUS', r.status_code)\n")
    r = _ssh(ssh_args, _remote(path, container, "docker exec -i \"$C\" python3 -"), code.encode())
    m = re.search(r"GATE_STATUS (\d+)", r.stdout.decode(errors="replace"))
    return int(m.group(1)) if m else None


def restore(ssh_args, container, path=REMOTE_PATH):
    r = _ssh(ssh_args, _remote(path, container,
             "docker exec \"$C\" sh -c 'if [ -f \"$0.prev\" ]; then mv \"$0.prev\" \"$0\"; echo RESTORED; fi' \"$P\""))
    return b"RESTORED" in r.stdout


def cleanup_prev(ssh_args, container, path=REMOTE_PATH):
    _ssh(ssh_args, _remote(path, container, "docker exec \"$C\" rm -f \"$P.prev\""))


def main(argv=None):
    ap = argparse.ArgumentParser(description="半自動重拿共用 SSO 閘門通行證並覆寫部署端檔案")
    ap.add_argument("--host", default=os.environ.get("M2K_MAIL_HOST", ""))
    ap.add_argument("--email", default=os.environ.get("SMTP_USERNAME", ""))
    ap.add_argument("--ssh", default=os.environ.get("M2K_NAS_SSH", ""))
    ap.add_argument("--container", default=os.environ.get("M2K_NAS_CONTAINER", "m2k-calendar"))
    ap.add_argument("--browser", choices=("playwright", "orca"), default=os.environ.get("M2K_BROWSER", "playwright"))
    ap.add_argument("--chromium", default=os.environ.get("M2K_CHROMIUM", ""))
    ap.add_argument("--timeout", type=int, default=300, help="等你核准的秒數，預設 300")
    ap.add_argument("--dry-run", action="store_true", help="只取得並驗證通行證，不寫伺服器")
    a = ap.parse_args(argv)
    if not a.host:
        sys.exit("需要 --host 或環境變數 M2K_MAIL_HOST")
    if not a.dry_run and not a.ssh:
        sys.exit("需要 --ssh 或環境變數 M2K_NAS_SSH（只想取得並驗證可加 --dry-run）")
    ssh_args = shlex.split(a.ssh)

    if a.browser == "orca":
        gate, expiry = acquire_orca(a.host, a.timeout)
    else:
        gate, expiry = acquire(a.host, a.email, a.timeout, a.chromium or None)
    print(f"已取得通行證（{len(gate)} 字元，不顯示內容）。驗證中……", flush=True)
    if expiry:
        left = (expiry - time.time()) / 86400
        print(f"瀏覽器端標示的到期時間：{time.strftime('%Y-%m-%d %H:%M', time.localtime(expiry))}（約 {left:.1f} 天後）")
    st = gate_status(a.host, gate)
    if st != 202:
        sys.exit(f"閘門不認這組通行證（/oauth2/auth 回 {st}），沒有動伺服器上的檔案。")
    print("本機驗證通過（閘門回 202）。")
    if a.dry_run:
        print("--dry-run：到此為止，沒有寫伺服器。")
        return 0
    ok, msg = upload(ssh_args, a.container, gate.encode("utf-8"))
    if not ok:
        sys.exit(f"寫入伺服器失敗：{msg}（舊檔未動，或已保留為 .prev）")
    rs = remote_status(ssh_args, a.container, a.host)
    if rs != 202:
        back = restore(ssh_args, a.container)
        sys.exit(f"從伺服器出口驗證沒過（回 {rs}），{'已還原舊檔' if back else '無法還原，請手動檢查 .prev'}。")
    cleanup_prev(ssh_args, a.container)
    print("完成：伺服器上的 /data/gate-cookie 已更新，從伺服器出口驗證通過（202）；程式讀檔會自動套用，不必重啟。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
