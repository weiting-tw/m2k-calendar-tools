#!/usr/bin/env python3
"""共用的純函式：從瀏覽器 cookie 挑出 SSO 閘門 cookie、算到期時間、驗證閘門認不認。
被 renew_gate_cookie.py（互動、人工核准）與 auto_renew_gate_cookie.py（無人值守、TOTP）共用，
這樣兩邊的「挑 cookie／算到期」邏輯是同一份、同一組測試涵蓋，不會各自長出不一致的行為。
這個檔案沒有任何組織專屬的值。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

UA = "Mozilla/5.0 (m2k-calendar)"
REMOTE_PATH = "/data/gate-cookie"

# 軟體通行金鑰用的虛擬 authenticator（Chrome DevTools Protocol 的 WebAuthn 網域）：註冊（register_gate_passkey.py）
# 與無人值守登入（auto_renew_gate_cookie.py 的 passkey 模式）要用同一組設定，金鑰才會在兩邊都被接受。
# 它像一把會自動回應的隨身金鑰：能存可探索憑證、回報「使用者已驗證」，並自動模擬使用者在場。
VIRTUAL_AUTHENTICATOR = {
    "protocol": "ctap2",
    "ctap2Version": "ctap2_1",
    "transport": "internal",
    "hasResidentKey": True,
    "hasUserVerification": True,
    "isUserVerified": True,
    "automaticPresenceSimulation": True,
}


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


