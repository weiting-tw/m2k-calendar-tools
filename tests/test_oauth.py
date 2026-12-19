#!/usr/bin/env python3
"""OAuth bridge 離線單元測試 — token 加解密與無狀態驗證邏輯。
需要 mcp + cryptography（用專案 venv 跑）:  .venv/bin/python tests/test_oauth.py
不連網、不需帳密。"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import _offline  # noqa: F401  擋掉對外連線，漏 stub 時整支失敗（見 tests/_offline.py）
os.environ["M2K_GATE_COOKIE_FILE"] = "/nonexistent/gate-cookie"     # 共用閘門 cookie 檔：預設不存在，各測試自己指定

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import AnyUrl

from mcp.shared.auth import OAuthClientInformationFull

import m2k_oauth as mo


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


run = asyncio.run

# 1) TokenCrypto: 回還、壞金鑰、竄改
key = AESGCM.generate_key(bit_length=256)
crypto = mo.TokenCrypto(key)
sealed = crypto.seal({"a": 1, "u": "x@example.com"})
check("seal/open 回還", crypto.open(sealed) == {"a": 1, "u": "x@example.com"})
check("token 有版本前綴", sealed.startswith("m2k1."))
other = mo.TokenCrypto(AESGCM.generate_key(bit_length=256))
check("換金鑰解不開", other.open(sealed) is None)
check("竄改解不開", crypto.open(sealed[:-4] + "AAAA") is None)
check("垃圾輸入回 None", crypto.open("m2k1.zzz") is None and crypto.open("") is None
      and crypto.open("Bearer x") is None)

# 2) provider 無狀態 token：型別、過期、client 綁定
provider = mo.M2KOAuthProvider(crypto, clients_path="/nonexistent/no.json")
tok = provider._mint("client-1", ["m2k"], "u@example.com", "pw")
at = run(provider.load_access_token(tok.access_token))
check("access token 解出憑證", at is not None and at.m2k_user == "u@example.com" and at.m2k_pass == "pw")
check("access token scope/client", at.scopes == ["m2k"] and at.client_id == "client-1")
check("refresh 不能當 access 用", run(provider.load_access_token(tok.refresh_token)) is None)

client1 = OAuthClientInformationFull(client_id="client-1",
                                     redirect_uris=[AnyUrl("http://127.0.0.1/cb")])
client2 = OAuthClientInformationFull(client_id="client-2",
                                     redirect_uris=[AnyUrl("http://127.0.0.1/cb")])
rt = run(provider.load_refresh_token(client1, tok.refresh_token))
check("refresh token 正常載入", rt is not None and rt.m2k_user == "u@example.com")
check("refresh token 綁定 client", run(provider.load_refresh_token(client2, tok.refresh_token)) is None)
check("access 不能當 refresh 用", run(provider.load_refresh_token(client1, tok.access_token)) is None)

new = run(provider.exchange_refresh_token(client1, rt, []))
check("refresh 換發新 access", run(provider.load_access_token(new.access_token)).m2k_user == "u@example.com")

expired = crypto.seal({"t": "a", "c": "client-1", "s": ["m2k"],
                       "u": "u@example.com", "p": "pw", "e": int(time.time()) - 10})
check("過期 access 拒絕", run(provider.load_access_token(expired)) is None)

# 3) 授權碼一次性與過期
params = dict(scopes=["m2k"], client_id="client-1", code_challenge="c",
              redirect_uri=AnyUrl("http://127.0.0.1/cb"),
              redirect_uri_provided_explicitly=True,
              m2k_user="u@example.com", m2k_pass="pw")
code = mo.CredAuthorizationCode(code="abc", expires_at=time.time() + 60, **params)
provider._codes["abc"] = code
check("授權碼載入", run(provider.load_authorization_code(client1, "abc")) is not None)
check("授權碼綁定 client", run(provider.load_authorization_code(client2, "abc")) is None)
tok2 = run(provider.exchange_authorization_code(client1, code))
check("授權碼換 token", run(provider.load_access_token(tok2.access_token)).m2k_pass == "pw")
check("授權碼一次性", run(provider.load_authorization_code(client1, "abc")) is None)
stale = mo.CredAuthorizationCode(code="old", expires_at=time.time() - 1, **params)
provider._codes["old"] = stale
check("過期授權碼拒絕", run(provider.load_authorization_code(client1, "old")) is None)

# 4) 已完成的 txn：舊分頁 GET /login 應顯示正向完成頁，而非「失效」
from starlette.requests import Request


def mk_get(query):
    return Request({"type": "http", "method": "GET",
                    "query_string": query.encode(), "headers": []})


provider._done["donetxn"] = time.time() + 60
done_resp = run(provider.login_page(mk_get("txn=donetxn")))
body = bytes(done_resp.body).decode()
check("已完成 txn → 200 完成頁", done_resp.status_code == 200 and "授權完成" in body)
miss_resp = run(provider.login_page(mk_get("txn=nope")))
check("未知 txn → 400 失效頁", miss_resp.status_code == 400 and "重新連接" in bytes(miss_resp.body).decode())
check("完成頁不含輸入框", "password" not in body)

# 5) DCR 上限：超過 MAX_CLIENTS 淘汰最舊註冊的 client
import tempfile

with tempfile.TemporaryDirectory() as td:
    p2 = mo.M2KOAuthProvider(crypto, clients_path=os.path.join(td, "clients.json"))
    orig_max = mo.MAX_CLIENTS
    mo.MAX_CLIENTS = 5
    try:
        for i in range(8):
            run(p2.register_client(OAuthClientInformationFull(
                client_id=f"c{i}", client_id_issued_at=1000 + i,
                redirect_uris=[AnyUrl("http://127.0.0.1/cb")])))
        check("DCR 上限生效", len(p2._clients) == 5)
        check("DCR 淘汰最舊", "c0" not in p2._clients and "c2" not in p2._clients
              and "c3" in p2._clients and "c7" in p2._clients)
    finally:
        mo.MAX_CLIENTS = orig_max

# 6) 聯絡人快取淘汰：先清過期、超上限淘汰最舊
import m2k_mcp_server as srv

orig_cap = srv._CACHE_MAX_USERS
srv._CACHE_MAX_USERS = 3
try:
    c = {}
    srv._cache_put(c, "old", {})
    c["old"] = (time.time() - srv._CONTACTS_TTL - 1, {})  # 弄成過期
    srv._cache_put(c, "a", {})
    check("快取清過期", "old" not in c)
    srv._cache_put(c, "b", {})
    srv._cache_put(c, "c", {})
    srv._cache_put(c, "d", {})  # 超過上限 3 → 淘汰最舊的 a
    check("快取上限淘汰最舊", len(c) == 3 and "a" not in c and "d" in c)
finally:
    srv._CACHE_MAX_USERS = orig_cap

# 7) 登入失敗節流：達上限回 429、不再打上游；失敗寫入 fail2ban 日誌
from urllib.parse import urlencode

from mcp.server.auth.provider import AuthorizationParams

calls = {"n": 0}


def _boom(auth, track=True):
    calls["n"] += 1
    calls.setdefault("track", []).append(track)
    raise mo.m2kcal.M2KError("bad password")


def mk_post(txn, ip="9.9.9.9"):
    body = urlencode({"txn": txn, "user": "x", "password": "y"}).encode()
    scope = {"type": "http", "method": "POST",
             "headers": [(b"content-type", b"application/x-www-form-urlencoded"),
                         (b"content-length", str(len(body)).encode())],
             "query_string": b"", "client": (ip, 1)}
    sent = {"v": False}

    async def receive():
        if sent["v"]:
            return {"type": "http.disconnect"}
        sent["v"] = True
        return {"type": "http.request", "body": body, "more_body": False}
    return Request(scope, receive)


client_ok = OAuthClientInformationFull(client_id="client-1",
                                       redirect_uris=[AnyUrl("http://127.0.0.1/cb")])


async def new_txn(p):
    params_obj = AuthorizationParams(
        state=None, scopes=["m2k"], code_challenge="c",
        redirect_uri=AnyUrl("http://127.0.0.1/cb"),
        redirect_uri_provided_explicitly=True, resource=None)
    loc = await p.authorize(client_ok, params_obj)
    return loc.split("txn=")[1]


orig_connect = mo.m2kcal.connect
mo.m2kcal.connect = _boom
with tempfile.TemporaryDirectory() as td:
    os.environ["M2K_AUTH_LOG"] = os.path.join(td, "auth.log")
    try:
        p3 = mo.M2KOAuthProvider(crypto, clients_path=os.path.join(td, "c.json"))
        statuses = []
        for _ in range(mo.FAIL_LIMIT_IP + 2):
            resp = run(p3.login_submit(mk_post(run(new_txn(p3)))))
            statuses.append(resp.status_code)
        check("節流前失敗回 401", statuses[0] == 401)
        check("達上限後回 429", statuses[-1] == 429 and statuses[-2] == 429)
        check("429 後不再打上游", calls["n"] == mo.FAIL_LIMIT_IP)
        check("登入頁驗證帳密不計入上游憑證失效保護（自有節流與 fail2ban 日誌，且帳號是剛打的未驗證字串）",
              calls["track"] and not any(calls["track"]))
        with open(os.environ["M2K_AUTH_LOG"]) as f:
            log = f.read()
        check("失敗寫入 fail2ban 日誌", log.count("m2k-login-fail ip=9.9.9.9") == mo.FAIL_LIMIT_IP)
        # 不同 IP 不受同一 IP 的節流影響（X-Forwarded-For 取第一個）
        resp2 = run(p3.login_submit(mk_post(run(new_txn(p3)), ip="8.8.8.8")))
        check("其他 IP 不被連坐", resp2.status_code == 401)
        # 日誌自我輪替：超過門檻換檔到 .1，不會無限成長
        logp = os.environ["M2K_AUTH_LOG"]
        orig_max = mo.AUTH_LOG_MAX
        mo.AUTH_LOG_MAX = 10  # 壓低門檻觸發輪替
        try:
            p3._record_fail("7.7.7.7")
            check("日誌輪替產生 .1", os.path.isfile(logp + ".1"))
            with open(logp) as f:
                check("輪替後新檔只剩最新一筆", f.read().count("m2k-login-fail") == 1)
        finally:
            mo.AUTH_LOG_MAX = orig_max
    finally:
        mo.m2kcal.connect = orig_connect
        del os.environ["M2K_AUTH_LOG"]

# 9) /mcp 回 401 的診斷：原因＋（過期 token 才有的）帳號＋真實來源 IP，寫日誌
import contextlib, io
import m2kcal as _m2kcal
import m2k_mcp_server as srv

_now = time.time()
_exp = crypto.seal({"t": "a", "e": _now - 60, "u": "who@example.com", "p": "pw", "c": "c", "s": ["m2k"]})
_ref = crypto.seal({"t": "r", "e": _now + 600, "u": "who@example.com", "p": "pw", "c": "c", "s": ["m2k"]})
check("diagnose：過期的 access token 解得開，指出是哪個帳號",
      provider.diagnose_access_token(_exp) == ("expired", "who@example.com"))
check("diagnose：換過金鑰的 token → unreadable、沒有帳號",
      provider.diagnose_access_token(other.seal({"t": "a", "e": _now + 600, "u": "z@example.com"})) == ("unreadable", ""))
check("diagnose：垃圾字串 → unreadable", provider.diagnose_access_token("not-a-token") == ("unreadable", ""))
check("diagnose：拿 refresh token 當 access → wrong-type", provider.diagnose_access_token(_ref)[0] == "wrong-type")

async def _drive(status, headers, method="POST", client=("172.18.0.1", 40000), path="/mcp"):
    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    sent = []
    async def send(m): sent.append(m)
    async def receive(): return {"type": "http.request", "body": b""}
    scope = {"type": "http", "path": path, "method": method, "client": client,
             "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}
    await srv._Auth401LogMiddleware(inner, provider)(scope, receive, send)
    return sent

def _logged(*a, **k):
    _m2kcal._audit_seen.clear()
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        sent = run(_drive(*a, **k))
    return buf.getvalue(), sent

_o, _sent = _logged(401, {})
check("401 日誌：沒有 XFF 時退回用連線來源（代理的 docker 閘道）當 ip",
      "reason=missing" in _o and "ip=172.18.0.1" in _o)
_o_hc, _ = _logged(401, {}, method="GET", client=("127.0.0.1", 37838))
check("401 日誌：容器健康檢查（本機、無 XFF、GET）不記", _o_hc == "")
_o, _sent = _logged(401, {"x-forwarded-for": "203.0.113.9, 172.18.0.1"})
check("401 日誌：沒帶 token → reason=missing，記真實來源 IP（取自 X-Forwarded-For）與 method",
      "reason=missing" in _o and "ip=203.0.113.9" in _o and "method=POST" in _o)
check("401 日誌：不改變回應（照樣把 401 送出去）", _sent and _sent[0]["status"] == 401)
_o, _ = _logged(401, {"authorization": "Bearer " + _exp, "x-forwarded-for": "198.51.100.7"})
check("401 日誌：過期 token → reason=expired 並記帳號", "reason=expired user=who@example.com ip=198.51.100.7" in _o)
check("401 日誌：絕不把 token 本身寫進日誌", _exp not in _o and _exp[5:25] not in _o)
_o, _ = _logged(401, {"authorization": "Bearer garbage"})
check("401 日誌：解不開的 token → reason=unreadable、帳號為 -", "reason=unreadable user=-" in _o)
_o, _ = _logged(401, {"authorization": "Basic abc"})
check("401 日誌：不是 Bearer → reason=not-bearer", "reason=not-bearer" in _o)
_o, _ = _logged(401, {"x-forwarded-for": "203.0.113.9"}, method="GET", client=("127.0.0.1", 1))
check("401 日誌：本機代理轉進來的 GET（有 XFF）不是健康檢查，要記", "reason=missing" in _o)
_o, _ = _logged(200, {"authorization": "Bearer " + _exp})
check("401 日誌：非 401 不記", _o == "")
_o, _ = _logged(401, {"authorization": "Bearer " + _exp}, path="/other")
check("401 日誌：非 /mcp 路徑不記", _o == "")
_m2kcal._audit_seen.clear()
buf = io.StringIO()
with contextlib.redirect_stderr(buf):
    run(_drive(401, {"authorization": "Bearer " + _exp})); run(_drive(401, {"authorization": "Bearer " + _exp}))
check("401 日誌：同一原因短時間重複只記一行（用戶端重試不洗版）", buf.getvalue().count("m2k-mcp-401") == 1)

_o_hc6, _ = _logged(401, {}, method="GET", client=("::ffff:127.0.0.1", 37838))
check("401 日誌：IPv4-mapped 本機位址（::ffff:127.0.0.1）的健康檢查同樣不記", _o_hc6 == "")
_o, _ = _logged(401, {"x-forwarded-for": "1.1.1.1 user=victim@example.com reason=expired"})
check("401 日誌：X-Forwarded-For 夾帶空白與 key=value 也偽造不出新欄位（不是合法 IP → 改記連線來源）",
      _o.count("user=") == 1 and _o.count("reason=") == 1 and "reason=missing user=-" in _o
      and "ip=172.18.0.1 method=POST" in _o and "victim" not in _o)
_o, _ = _logged(401, {"x-forwarded-for": "9.9.9.9\nm2k-mcp-401 reason=expired user=victim ip=1.1.1.1"})
check("401 日誌：換行不能偽造出第二行日誌", _o.count("\n") == 1)


# 9b) 來源 IP：X-Forwarded-For 用戶端能自己填，只信自家代理補上的那幾格（M2K_TRUSTED_PROXY_HOPS）
import m2k_guard as _g
_hops0 = os.environ.pop("M2K_TRUSTED_PROXY_HOPS", None)
try:
    check("來源 IP：沒設代理層數 → 沿用舊行為取最左邊", _g.client_ip("203.0.113.9, 10.0.0.1", "172.18.0.1") == "203.0.113.9")
    check("來源 IP：不是合法 IP（夾帶文字）→ 改用連線來源",
          _g.client_ip("1.1.1.1 m2k-login-fail ip=2.2.2.2", "172.18.0.1") == "172.18.0.1")
    check("來源 IP：沒有 X-Forwarded-For → 連線來源", _g.client_ip("", "172.18.0.1") == "172.18.0.1")
    os.environ["M2K_TRUSTED_PROXY_HOPS"] = "1"
    check("來源 IP：一層代理 → 取最右邊（代理補上的），用戶端自己塞在前面的值無效",
          _g.client_ip("6.6.6.6, 203.0.113.9", "172.18.0.1") == "203.0.113.9")
    check("來源 IP：一層代理、用戶端沒塞 → 就是那一格", _g.client_ip("203.0.113.9", "172.18.0.1") == "203.0.113.9")
    check("來源 IP：IPv6 也認得", _g.client_ip("2001:db8::1", "x") == "2001:db8::1")
    os.environ["M2K_TRUSTED_PROXY_HOPS"] = "2"
    check("來源 IP：兩層代理 → 取從右數第二格", _g.client_ip("6.6.6.6, 203.0.113.9, 10.0.0.1", "x") == "203.0.113.9")
    check("來源 IP：格數比代理層數少（整串可疑）→ 連線來源", _g.client_ip("203.0.113.9", "172.18.0.1") == "172.18.0.1")
    os.environ["M2K_TRUSTED_PROXY_HOPS"] = "0"
    check("來源 IP：設成 0 → 完全不看標頭", _g.client_ip("203.0.113.9", "172.18.0.1") == "172.18.0.1")
finally:
    if _hops0 is None:
        os.environ.pop("M2K_TRUSTED_PROXY_HOPS", None)
    else:
        os.environ["M2K_TRUSTED_PROXY_HOPS"] = _hops0

# 9c) 登入頁的錯誤訊息可能帶上游回來的內容（轉址路徑、例外文字）：一律跳脫，不能變成 HTML；
#     fail2ban 日誌只寫合法 IP
with tempfile.TemporaryDirectory() as td:
    _pe = mo.M2KOAuthProvider(crypto, clients_path=os.path.join(td, "c.json"))
    _he = _pe._login_html('x"><script>', '轉址到 /oauth2/<script>alert(1)</script>')
    check("登入頁錯誤訊息跳脫成純文字", "<script>alert(1)" not in _he and "&lt;script&gt;alert(1)&lt;/script&gt;" in _he)
    check("登入頁 txn 隱藏欄位跳脫", 'value="x&quot;&gt;&lt;script&gt;"' in _he)
    _logp0 = os.environ.get("M2K_AUTH_LOG")
    os.environ["M2K_AUTH_LOG"] = os.path.join(td, "auth.log")
    try:
        _pe._record_fail("1.1.1.1 m2k-login-fail ip=2.2.2.2")
        with open(os.environ["M2K_AUTH_LOG"]) as f:
            _al = f.read()
        check("fail2ban 日誌：就算傳進來的不是乾淨 IP，也偽造不出第二個 ip= 欄位", _al.count("ip=") == 1)
    finally:
        if _logp0 is None:
            os.environ.pop("M2K_AUTH_LOG", None)
        else:
            os.environ["M2K_AUTH_LOG"] = _logp0


# 10) 登入頁的 webmail Cookie：M2K_REQUIRE_COOKIE 決定必填或選填；有閘門 cookie 時只封閘門部分進 token
from urllib.parse import parse_qs, urlparse


def mk_post_c(txn, cookie, ip="9.9.9.9"):
    body = urlencode({"txn": txn, "user": "x", "password": "y", "cookie": cookie}).encode()
    scope = {"type": "http", "method": "POST",
             "headers": [(b"content-type", b"application/x-www-form-urlencoded"),
                         (b"content-length", str(len(body)).encode())],
             "query_string": b"", "client": (ip, 1)}
    sent = {"v": False}

    async def receive():
        if sent["v"]:
            return {"type": "http.disconnect"}
        sent["v"] = True
        return {"type": "http.request", "body": body, "more_body": False}
    return Request(scope, receive)


_GATE = "_oauth2_proxy_0=A; _oauth2_proxy_1=B"
_saved_env = os.environ.pop("M2K_REQUIRE_COOKIE", None)
_saved_fns = (mo.m2kcal.connect, mo.m2kcal.session_cookie, mo.m2kcal.fetch_schedule)
_log = {"connect": 0, "session": [], "fetch": []}


def _connect_ok(auth, track=True):
    _log["connect"] += 1


def _session_ok(auth, force=False, gate="", track=True):
    _log["session"].append((force, gate, track))
    return gate + "; key=NEWKEY"


def _fetch_ok(ck, email, s, e):
    _log["fetch"].append(ck)
    return []


mo.m2kcal.connect, mo.m2kcal.session_cookie, mo.m2kcal.fetch_schedule = _connect_ok, _session_ok, _fetch_ok
with tempfile.TemporaryDirectory() as td:
    pq = mo.M2KOAuthProvider(crypto, clients_path=os.path.join(td, "c.json"))
    try:
        # 表單：預設選填（摺疊、不帶 required）；M2K_REQUIRE_COOKIE=1 → 必填（展開、textarea required）
        _opt = pq._login_html("t")
        check("預設：webmail Cookie 欄位選填（摺疊、不強制）", "<details>" in _opt and "選填" in _opt
              and 'name="cookie" rows="4" required' not in _opt)
        for _v in ("1", "true", "YES", " on "):
            os.environ["M2K_REQUIRE_COOKIE"] = _v
            check(f"M2K_REQUIRE_COOKIE={_v!r} → 必填", mo.require_cookie())
        for _v in ("", "0", "false", "no", "off", "maybe"):
            os.environ["M2K_REQUIRE_COOKIE"] = _v
            check(f"M2K_REQUIRE_COOKIE={_v!r} → 仍是選填", not mo.require_cookie())
        os.environ["M2K_REQUIRE_COOKIE"] = "1"
        _req = pq._login_html("t")
        check("必填：欄位直接展開（不摺疊）、textarea 帶 required、標示必填",
              "<details>" not in _req and 'name="cookie" rows="4" required' in _req and "必填" in _req)
        check("兩種模式的表單都說明 key 不用貼、只要 _oauth2_proxy_*",
              all("_oauth2_proxy_0" in h and "key 不用" in h for h in (_opt, _req)))

        # 必填：空的／沒有閘門 cookie 在送上游之前就擋下，不算密碼嘗試
        _n0 = _log["connect"]
        r_empty = run(pq.login_submit(mk_post_c(run(new_txn(pq)), "")))
        r_nogate = run(pq.login_submit(mk_post_c(run(new_txn(pq)), "key=abc; dtSa=-")))
        check("必填＋沒貼 Cookie → 400、說明必填", r_empty.status_code == 400 and "必須貼" in r_empty.body.decode())
        check("必填＋貼的沒有 _oauth2_proxy → 400、點名要整串", r_nogate.status_code == 400
              and "找不到 SSO 閘門" in r_nogate.body.decode())
        check("這兩種都沒打上游、也沒發 code", _log["connect"] == _n0 and not pq._codes)

        # 必填＋有效閘門 cookie：用和日後呼叫相同的路驗證，token 只封閘門 cookie（丟掉短效的 key）
        r_ok = run(pq.login_submit(mk_post_c(run(new_txn(pq)), "key=OLD; " + _GATE + "; dtSa=-")))
        check("必填＋有效閘門 cookie → 轉回用戶端（302）", r_ok.status_code == 302)
        check("驗證走自動換 key 的路徑（force、帶閘門），再用換到的 key 查自己",
              _log["session"] == [(True, _GATE, False)] and _log["fetch"] == [_GATE + "; key=NEWKEY"])
        _code = parse_qs(urlparse(r_ok.headers["location"]).query)["code"][0]
        _ac = run(pq.load_authorization_code(client_ok, _code))
        check("授權碼只帶閘門 cookie（沒有 key、追蹤 cookie）", _ac.m2k_cookie == _GATE)
        _tok = run(pq.exchange_authorization_code(client_ok, _ac))
        check("access／refresh token 解開後 cookie 也只有閘門部分",
              pq.crypto.open(_tok.access_token)["k"] == _GATE and pq.crypto.open(_tok.refresh_token)["k"] == _GATE)

        # 必填＋閘門 cookie 已失效：當場退回，不發 code
        def _session_dead(auth, force=False, gate="", track=True):
            raise mo.m2kcal.M2KError("SSO 閘門沒接受貼上的 Cookie：已失效或過期")
        mo.m2kcal.session_cookie = _session_dead
        _codes_before = len(pq._codes)
        r_dead = run(pq.login_submit(mk_post_c(run(new_txn(pq)), _GATE)))
        check("閘門 cookie 失效 → 401、帶出原因、不發 code",
              r_dead.status_code == 401 and "webmail 驗證沒過" in r_dead.body.decode()
              and len(pq._codes) == _codes_before)
        mo.m2kcal.session_cookie = _session_ok

        # 選填模式（預設）行為不變：沒貼就不驗證；貼了沒有閘門 cookie 的舊式 Cookie → 原樣驗證、原樣封入
        os.environ.pop("M2K_REQUIRE_COOKIE", None)
        _log["session"].clear(); _log["fetch"].clear()
        r_none = run(pq.login_submit(mk_post_c(run(new_txn(pq)), "")))
        check("選填＋沒貼 Cookie → 通過、不做 Cookie 驗證", r_none.status_code == 302 and not _log["fetch"])
        r_old = run(pq.login_submit(mk_post_c(run(new_txn(pq)), "key=OLDSTYLE")))
        _code2 = parse_qs(urlparse(r_old.headers["location"]).query)["code"][0]
        check("選填＋舊式 Cookie（沒有閘門）→ 原樣驗證、原樣封入，不呼叫自動換",
              _log["fetch"] == ["key=OLDSTYLE"] and not _log["session"]
              and run(pq.load_authorization_code(client_ok, _code2)).m2k_cookie == "key=OLDSTYLE")
    finally:
        mo.m2kcal.connect, mo.m2kcal.session_cookie, mo.m2kcal.fetch_schedule = _saved_fns
        if _saved_env is None:
            os.environ.pop("M2K_REQUIRE_COOKIE", None)
        else:
            os.environ["M2K_REQUIRE_COOKIE"] = _saved_env


# 11) 部署有共用閘門 cookie：M2K_REQUIRE_COOKIE 不再強迫每人貼；表單改說通常不用貼
import tempfile as _tf11
_gd = _tf11.mkdtemp()
_gf11 = os.path.join(_gd, "gate-cookie")
os.environ["M2K_GATE_COOKIE_FILE"] = _gf11
os.environ["M2K_REQUIRE_COOKIE"] = "1"
_fns11 = (mo.m2kcal.connect, mo.m2kcal.session_cookie, mo.m2kcal.fetch_schedule)
mo.m2kcal.connect = lambda auth, track=True: None
with tempfile.TemporaryDirectory() as td:
    pq2 = mo.M2KOAuthProvider(crypto, clients_path=os.path.join(td, "c.json"))
    try:
        check("沒有共用閘門檔＋M2K_REQUIRE_COOKIE=1 → 必填", mo.require_cookie() and "（必填）" in pq2._login_html("t"))
        open(_gf11, "w").write("_oauth2_proxy_0=SHARED")
        _h11 = pq2._login_html("t")
        check("有共用閘門檔 → M2K_REQUIRE_COOKIE 不生效（選填、摺疊），並說明通常不用貼",
              not mo.require_cookie() and "<details>" in _h11 and "共用通行證" in _h11 and "（必填）" not in _h11
              and 'name="cookie" rows="4" required' not in _h11)
        check("登入頁不會把共用通行證的內容印出來", "SHARED" not in _h11 and "SHARED" not in pq2._login_html("t", "錯誤訊息"))
        r11 = run(pq2.login_submit(mk_post_c(run(new_txn(pq2)), "")))
        check("有共用閘門檔 → 不貼 Cookie 也能完成授權（302）", r11.status_code == 302)
        _code11 = parse_qs(urlparse(r11.headers["location"]).query)["code"][0]
        check("授權碼裡沒有 Cookie（用的是共用的，不是個人的）", run(pq2.load_authorization_code(client_ok, _code11)).m2k_cookie == "")
        os.remove(_gf11)
        r11b = run(pq2.login_submit(mk_post_c(run(new_txn(pq2)), "")))
        check("共用閘門檔被拿掉 → 又回到必填（400）", r11b.status_code == 400)
    finally:
        mo.m2kcal.connect, mo.m2kcal.session_cookie, mo.m2kcal.fetch_schedule = _fns11
        os.environ.pop("M2K_REQUIRE_COOKIE", None)
        os.environ["M2K_GATE_COOKIE_FILE"] = "/nonexistent/gate-cookie"
        import shutil as _sh11; _sh11.rmtree(_gd, ignore_errors=True)

print("\n全部通過 ✅")
