#!/usr/bin/env python3
"""替 sidecar 註冊一把專用的「軟體通行金鑰」並封存起來（M2K_RENEW_MODE=passkey 用）。

為什麼：帳號用密碼登入時，密碼定期到期、每換一次都得重新封存；通行金鑰沒有密碼，也沒有這個週期。
做法：在你自己的電腦開一個有畫面的 Chromium，掛上瀏覽器內建的「虛擬 authenticator」（Chrome DevTools
Protocol 的 WebAuthn 網域），你在視窗裡照平常的方式登入並新增一把通行金鑰；金鑰就由虛擬 authenticator
產生、留在這個瀏覽器的記憶體裡。你回到終端機按 Enter 後，這支腳本把那把金鑰（含私鑰）匯出、加密成檔案，
給 auto_renew_gate_cookie.py 的 passkey 模式使用。私鑰只進加密檔，不印出、不落未加密的檔案。

這把金鑰是一個「單獨就能登入」的憑證（沒有手機核准這一步），誰拿到加密檔又拿到解密金鑰就能登入你的帳號：
  - 加密檔與解密金鑰分開放，跟 seal_renew_secret.py 一樣（<out>.enc、<out>.key，都是 600）。
  - 隨時可以在 https://mysignins.microsoft.com/security-info 刪掉這把通行金鑰來撤銷，不必改密碼。

步驟（執行後照視窗操作）：
  1. 在跳出的視窗登入（帳號、密碼、手機核准）。登入時如果停在「臉部、指紋、PIN 或安全性金鑰」，
     選「使用我的密碼」（這個視窗裡的虛擬金鑰一開始是空的）。
  2. 到「安全性資訊」→「新增登入方法」→ 選「通行金鑰」（不要選「Microsoft Authenticator 中的通行金鑰」），
     照精靈做完，名稱可以取成方便辨認的，例如 nas-m2k。
  3. 回到終端機按 Enter。

用法：python3 scripts/register_gate_passkey.py --out /path/to/local/dir/renew-passkey
需要：pip install playwright cryptography；playwright install chromium（或用 --chromium 指定現成的瀏覽器）。
"""
import argparse
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secret_seal  # noqa: E402
from gate_cookie_lib import VIRTUAL_AUTHENTICATOR  # noqa: E402

START_URL = "https://mysignins.microsoft.com/security-info"


def _write_private(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)          # 檔案已存在時 os.open 的 mode 不會生效；先收權限再寫內容
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def pick_credential(credentials):
    """從虛擬 authenticator 匯出的憑證裡挑出要封存的那一把：可探索憑證，最後一把（最新註冊的）。"""
    found = [c for c in credentials if c.get("isResidentCredential") and c.get("privateKey") and c.get("credentialId")]
    return found[-1] if found else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="註冊一把軟體通行金鑰並封存，供無人值守重拿腳本的 passkey 模式使用")
    ap.add_argument("--out", required=True, help="輸出檔案前綴，例如 /path/to/renew-passkey（會產生 .enc 與 .key）")
    ap.add_argument("--email", default=os.environ.get("SMTP_USERNAME", ""), help="SSO 登入帳號；省略則互動輸入")
    ap.add_argument("--chromium", default=os.environ.get("M2K_CHROMIUM", ""), help="瀏覽器執行檔路徑；沒設就用 playwright 裝的")
    ap.add_argument("--done-file", default="", help="不按 Enter：這個檔案一出現就當作新增完成（沒有互動終端機時用）")
    a = ap.parse_args(argv)

    email = a.email or input("登入帳號 email: ").strip()
    if not email:
        sys.exit("需要帳號，已取消。")
    enc_path, key_path = a.out + ".enc", a.out + ".key"
    # 輸出路徑要在開瀏覽器「之前」確認：私鑰只存在瀏覽器記憶體裡，關掉視窗後才發現寫不進去就沒了，
    # 帳號上還會留一把沒人持有的通行金鑰
    out_dir = os.path.dirname(os.path.abspath(a.out))
    if not os.path.isdir(out_dir) or not os.access(out_dir, os.W_OK):
        sys.exit(f"輸出資料夾不存在或不能寫入：{out_dir}。已取消（還沒有開瀏覽器）。")
    for f in (enc_path, key_path):
        if os.path.exists(f):
            sys.exit(f"{f} 已經存在，不覆寫（那可能是正在使用的金鑰）。請換 --out 或先自己刪掉。已取消（還沒有開瀏覽器）。")

    from playwright.sync_api import sync_playwright

    profile = tempfile.mkdtemp(prefix="m2k-passkey-")
    cred = None
    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                profile, headless=False, executable_path=a.chromium or None, viewport={"width": 1100, "height": 800})
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                cdp = ctx.new_cdp_session(page)
                cdp.send("WebAuthn.enable", {"enableUI": False})
                auth = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": VIRTUAL_AUTHENTICATOR})["authenticatorId"]
                page.goto(START_URL, wait_until="domcontentloaded")
                print("已開啟視窗。請照檔案開頭的步驟：登入 → 安全性資訊 → 新增登入方法 → 通行金鑰，完成後回到這裡。", flush=True)
                if a.done_file:
                    while not os.path.exists(a.done_file):
                        time.sleep(1)
                else:
                    input("通行金鑰新增完成後，按 Enter 繼續（要放棄就按 Ctrl+C）：")
                cred = pick_credential(cdp.send("WebAuthn.getCredentials", {"authenticatorId": auth})["credentials"])
            finally:
                ctx.close()
    finally:
        import shutil
        shutil.rmtree(profile, ignore_errors=True)          # 整個 profile 刪掉，不留登入狀態

    if not cred:
        sys.exit("沒有在視窗裡找到新註冊的通行金鑰（精靈可能沒做完，或被組織的政策拒絕），沒有寫任何檔案。")
    key = secret_seal.generate_key()
    _write_private(enc_path, secret_seal.seal(key, {"email": email, "passkey": cred}))
    _write_private(key_path, secret_seal.key_to_text(key).encode())
    print(f"已寫入（都是 600）：\n  {enc_path}（密文，內含通行金鑰的私鑰，之後放到 NAS 的專屬 volume）\n"
          f"  {key_path}（解密金鑰，之後設進 sidecar 容器的環境變數，不要放進 /data）\n"
          f"金鑰資訊：rpId={cred.get('rpId')} 簽章計數={cred.get('signCount')}（私鑰沒有顯示）。\n"
          "兩個檔案不要放在同一個地方；放進 NAS 之後請刪除或移到密碼管理器。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
