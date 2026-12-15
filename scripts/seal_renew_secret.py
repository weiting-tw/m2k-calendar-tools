#!/usr/bin/env python3
"""互動式封存：把登入 SSO 要用的帳號、密碼，以及（選填）TOTP 金鑰（驗證器 App「使用其他驗證器應用程式」
顯示的那串 base32 文字，不是手機上算出的 6 位數代碼）封進一個加密檔，給無人值守的
auto_renew_gate_cookie.py 用。只在你自己的電腦上跑；輸入一律用隱藏輸入（getpass），
不經過參數列、不印出來、不落未加密的明文。

TOTP 金鑰留空＝approval 模式（M2K_RENEW_MODE=approval）：封存檔只有帳號與密碼，登入時改由你在手機
Authenticator 輸入 Telegram 傳來的數字核准，NAS 上不存 TOTP 金鑰。要 totp 模式（全程無人值守）就填金鑰。

輸出兩個檔案，分開放（任何一個單獨外洩都還原不了）：
  <out>.enc   加密後的密文，之後要放到 NAS 的專屬 volume（sidecar 容器才讀得到，/data 不放）
  <out>.key   解密金鑰，之後要設進 sidecar 容器自己的環境變數（NAS 的 compose，不是 /data）
兩個檔案都 chmod 600；這支腳本結束後，上面兩個檔案本身仍是本機上的明文/半明文機密，
用完放進去之後請自行刪除或移到密碼管理器，不要留在這台電腦的一般資料夾裡。

用法：python3 scripts/seal_renew_secret.py --out /path/to/local/dir/renew（檔案沒有執行權限，要用 python3 呼叫）
"""
import argparse
import getpass
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import secret_seal  # noqa: E402
from totp import totp as _totp_once  # noqa: E402


def _write_private(path: str, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def main(argv=None):
    ap = argparse.ArgumentParser(description="封存帳密＋TOTP 金鑰，供無人值守重拿腳本使用")
    ap.add_argument("--out", required=True, help="輸出檔案前綴，例如 /path/to/renew（會產生 .enc 與 .key）")
    ap.add_argument("--email", default=os.environ.get("SMTP_USERNAME", ""), help="SSO 登入帳號；省略則互動輸入")
    a = ap.parse_args(argv)

    email = a.email or input("登入帳號 email: ").strip()
    password = getpass.getpass("密碼（輸入不會顯示）: ")
    totp_secret = getpass.getpass("TOTP base32 金鑰（新增『其他驗證器應用程式』時顯示的那串；留空＝改用 Telegram 數字核准，不存金鑰。輸入不會顯示）: ").strip()
    totp_secret = re.sub(r"\s+", "", totp_secret)
    if not (email and password):
        sys.exit("帳號與密碼都要有值，已取消。")

    cred = {"email": email, "password": password}
    if totp_secret:
        try:
            code = _totp_once(totp_secret)
        except Exception as e:
            sys.exit(f"這組 TOTP 金鑰格式不對，算不出驗證碼（{type(e).__name__}）：多半是 base32 打錯或漏貼了幾個字。")
        ok = input(f"用這組金鑰現在算出的驗證碼是 {code}，去 Authenticator App 比對是否一致 [y/N]: ").strip().lower()
        if ok != "y":
            sys.exit("使用者沒有確認驗證碼一致，已取消（金鑰打錯的話，之後登入永遠不會過）。")
        cred["totp_secret"] = totp_secret

    key = secret_seal.generate_key()
    blob = secret_seal.seal(key, cred)
    enc_path, key_path = a.out + ".enc", a.out + ".key"
    _write_private(enc_path, blob)
    _write_private(key_path, secret_seal.key_to_text(key).encode())
    print(f"已寫入（都是 600）：\n  {enc_path}（密文，之後放到 NAS 的專屬 volume）\n"
          f"  {key_path}（解密金鑰，之後設進 sidecar 容器的環境變數，不要放進 /data）\n"
          "兩個檔案都不要一起複製到同一個地方；放進去之後請刪除或移到密碼管理器，不要留在一般資料夾。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
