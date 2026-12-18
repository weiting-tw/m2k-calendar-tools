#!/usr/bin/env python3
"""
m2k OAuth bridge — 讓 claude.ai Connectors（手機/網頁版）能連 m2k MCP server。

設計：無狀態加密 token（伺服器不保存任何憑證）
  1. 用戶端走標準 OAuth 2.1（動態註冊 + PKCE，由 mcp SDK 處理端點）。
  2. /authorize 會把使用者導到本模組的 /login 頁，輸入 m2k 帳號＋
     應用程式專用密碼；bridge 先打一次 CalDAV 驗證。
  3. 驗證通過後，把憑證用伺服器金鑰 AES-GCM 加密封進 access/refresh
     token。之後每個 MCP 請求由 token 解密取回憑證，pass-through 給
     CalDAV。伺服器端沒有憑證資料庫；撤銷＝使用者撤掉應用程式專用密碼。

金鑰：環境變數 M2K_BRIDGE_KEY（urlsafe base64 的 32 bytes）優先；
     否則用專案根目錄 .bridge-key（首次啟動自動產生，chmod 600）。
     換金鑰＝所有已發 token 立即失效。

需要：pip install cryptography（其餘同 MCP server）。
"""
import datetime as dt
import html
import json
import os
import secrets
import sys
import time
from urllib.parse import urlencode, urlparse, urlunparse

import anyio
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

import m2kcal
from _version import __version__, SOURCE_URL

SCOPE = "m2k"
ACCESS_TTL = 3600            # access token 1 小時
REFRESH_TTL = 30 * 24 * 3600  # refresh token 30 天
TXN_TTL = 600                # /authorize → /login 完成的時限
CODE_TTL = 300               # 授權碼時限
DONE_TTL = 600               # 記住「已完成授權」的 txn，讓舊分頁看到正確的成功訊息
MAX_LOGIN_TRIES = 5          # 同一授權交易的密碼錯誤上限（防透過 /login 暴力猜測）
MAX_CLIENTS = 200            # DCR 開放註冊的上限：超過就淘汰最舊的 client
                             # （防匿名灌爆 clients 檔；被淘汰的 client 重新註冊即可）
# 失敗節流：Mail2000 會把「短時間多次錯誤密碼」的來源 IP 整個防火牆封鎖
# （已實際發生）。bridge 對上游而言是單一 IP，被封＝全部使用者斷線，
# 所以寧可先在這裡拒絕，也不能把失敗流量透傳給上游。
FAIL_WINDOW = 900            # 失敗計數的滑動視窗（秒）
FAIL_LIMIT_IP = 8            # 同一來源 IP 視窗內的失敗上限
FAIL_LIMIT_GLOBAL = 20       # 全 server 視窗內的失敗上限（斷路器）
AUTH_LOG_MAX = 5 * 1024 * 1024  # auth.log 自我輪替門檻：超過換檔（保留一份 .1），
                                # 否則攻擊流量會拿日誌灌爆磁碟
DEFAULT_DOMAIN = os.environ.get("M2K_DOMAIN", "gss.com.tw")  # 帳號沒打 @ 時自動補

_SEC_HEADERS = {             # /login 頁安全標頭：防點擊劫持、不快取憑證頁
    "X-Frame-Options": "DENY",
    # 不能設 form-action：Chrome 會拿它檢查「表單 POST 後的 302 重導目標」，
    # 而登入成功後必須 302 到 client 的 redirect_uri（不同 origin），鎖 'self' 會整個擋掉。
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                               "script-src 'unsafe-inline'; "
                               "frame-ancestors 'none'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_KEY_PATH = os.environ.get("M2K_BRIDGE_KEY_FILE") or os.path.join(ROOT, ".bridge-key")
DEFAULT_CLIENTS_PATH = os.environ.get("M2K_OAUTH_CLIENTS") or os.path.join(ROOT, ".oauth-clients.json")


# ---------- token 加解密（憑證只存在於 token 密文內） ----------
def require_cookie() -> bool:
    """環境變數 M2K_REQUIRE_COOKIE 為真值時，登入頁的 webmail Cookie 欄位改成必填
    （mail 前面有 SSO 閘門、整個部署都要靠它換 webmail session 的環境）。每次請求現讀，改了不用重編。
    部署端已提供共用閘門 cookie（m2kcal.shared_gate）時不必每人貼，這個設定就不生效。"""
    return (os.environ.get("M2K_REQUIRE_COOKIE", "").strip().lower() in ("1", "true", "yes", "on")
            and not m2kcal.shared_gate())


class TokenCrypto:
    _AAD = b"m2k-bridge-v1"

    def __init__(self, key: bytes):
        self._aead = AESGCM(key)

    @staticmethod
    def load_key(path=DEFAULT_KEY_PATH) -> bytes:
        import base64
        env = os.environ.get("M2K_BRIDGE_KEY")
        if env:
            return base64.urlsafe_b64decode(env)
        if os.path.isfile(path):
            with open(path) as f:
                return base64.urlsafe_b64decode(f.read().strip())
        key = AESGCM.generate_key(bit_length=256)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(base64.urlsafe_b64encode(key).decode())
        return key

    def seal(self, payload: dict) -> str:
        import base64
        nonce = secrets.token_bytes(12)
        ct = self._aead.encrypt(nonce, json.dumps(payload).encode("utf-8"), self._AAD)
        return "m2k1." + base64.urlsafe_b64encode(nonce + ct).decode().rstrip("=")

    def open(self, token: str) -> dict | None:
        """解不開/被竄改/格式錯 → None（不丟例外，交由呼叫端視為無效 token）。"""
        import base64
        if not isinstance(token, str) or not token.startswith("m2k1."):
            return None
        body = token[5:]
        try:
            raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
            data = self._aead.decrypt(raw[:12], raw[12:], self._AAD)
            return json.loads(data)
        except Exception:
            return None


# ---------- 帶憑證的 token 模型（只在伺服器行程內，不外露） ----------
class CredAuthorizationCode(AuthorizationCode):
    m2k_user: str = ""
    m2k_pass: str = ""
    m2k_cookie: str = ""   # 選填：webmail Cookie，查他人行事曆用；同樣只封在 token 裡


class CredRefreshToken(RefreshToken):
    m2k_user: str = ""
    m2k_pass: str = ""
    m2k_cookie: str = ""


class CredAccessToken(AccessToken):
    m2k_user: str = ""
    m2k_pass: str = ""
    m2k_cookie: str = ""


def _merge_query(url: str, extra: dict) -> str:
    parts = urlparse(url)
    q = parts.query + ("&" if parts.query else "") + urlencode(extra)
    return urlunparse(parts._replace(query=q))


class M2KOAuthProvider:
    """OAuthAuthorizationServerProvider 實作。
    狀態僅有：已註冊 client（存 JSON 檔，重啟保留）、進行中的授權交易
    與授權碼（記憶體、短效）。token 本身無狀態。"""

    def __init__(self, crypto: TokenCrypto, clients_path=DEFAULT_CLIENTS_PATH):
        self.crypto = crypto
        self.clients_path = clients_path
        self._clients: dict[str, dict] = {}
        if os.path.isfile(clients_path):
            try:
                with open(clients_path) as f:
                    self._clients = json.load(f)
            except Exception:
                self._clients = {}
        # txn → {cid, params, exp, tries}；tries 達上限即作廢該授權交易
        self._pending: dict[str, dict] = {}
        self._codes: dict[str, CredAuthorizationCode] = {}
        self._done: dict[str, float] = {}  # 已成功完成的 txn → 到期時間
        self._fails: dict[str, list[float]] = {}  # 來源 IP（"*"=全域）→ 失敗時間戳

    # --- client 註冊（DCR） ---
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        data = self._clients.get(client_id)
        return OAuthClientInformationFull.model_validate(data) if data else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self._clients[client_info.client_id] = client_info.model_dump(mode="json")
        if len(self._clients) > MAX_CLIENTS:
            for cid in sorted(self._clients,
                              key=lambda c: self._clients[c].get("client_id_issued_at") or 0
                              )[:len(self._clients) - MAX_CLIENTS]:
                del self._clients[cid]
        tmp = self.clients_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._clients, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.clients_path)

    # --- 授權流程 ---
    async def authorize(self, client: OAuthClientInformationFull,
                        params: AuthorizationParams) -> str:
        self._prune()
        txn = secrets.token_urlsafe(24)
        self._pending[txn] = {"cid": client.client_id, "params": params,
                              "exp": time.time() + TXN_TTL, "tries": 0}
        return "/login?" + urlencode({"txn": txn})

    def _prune(self):
        now = time.time()
        self._pending = {k: v for k, v in self._pending.items() if v["exp"] > now}
        self._codes = {k: v for k, v in self._codes.items() if v.expires_at > now}
        self._done = {k: v for k, v in self._done.items() if v > now}
        self._fails = {k: ts for k, ts in
                       ((k, [t for t in v if now - t < FAIL_WINDOW])
                        for k, v in self._fails.items()) if ts}

    @staticmethod
    def _client_ip(request: Request) -> str:
        xff = request.headers.get("x-forwarded-for", "")
        if xff:
            return xff.split(",")[0].strip()
        return request.client.host if request.client else "?"

    def _throttled(self, ip: str) -> bool:
        now = time.time()
        for k in (ip, "*"):
            self._fails[k] = [t for t in self._fails.get(k, []) if now - t < FAIL_WINDOW]
        return (len(self._fails.get(ip, [])) >= FAIL_LIMIT_IP
                or len(self._fails.get("*", [])) >= FAIL_LIMIT_GLOBAL)

    def _record_fail(self, ip: str, log: bool = True) -> None:
        now = time.time()
        self._fails.setdefault(ip, []).append(now)
        self._fails.setdefault("*", []).append(now)
        # 固定格式寫入失敗日誌，供主機層 fail2ban 監看並在防火牆 ban 掉來源
        path = os.environ.get("M2K_AUTH_LOG") if log else None
        if path:
            try:
                try:
                    if os.path.getsize(path) > AUTH_LOG_MAX:
                        os.replace(path, path + ".1")  # 自我輪替，fail2ban 會照檔名重新跟
                except FileNotFoundError:
                    pass
                with open(path, "a") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S")
                            + f" m2k-login-fail ip={m2kcal.log_field(ip)}\n")   # XFF 是外部輸入：不能夾帶出第二個 ip= 欄位
            except OSError as e:
                if not getattr(self, "_authlog_warned", False):
                    self._authlog_warned = True
                    print(f"警告：無法寫入 M2K_AUTH_LOG（{path}）：{e}；"
                          "fail2ban 日誌功能停用（檢查掛載目錄對 UID 10001 的寫入權限）",
                          file=sys.stderr)

    def _login_html(self, txn: str, error: str = "") -> str:
        # 訊息可能夾帶上游回的文字（webmail 的錯誤訊息、導向路徑），一律跳脫再放進頁面
        err = f'<p class="err">{html.escape(error)}</p>' if error else ""
        howto = ('<p class="note">已登入的 webmail → F12 → Network → 任一請求 → Request Headers → '
                 '複製<b>整串</b> Cookie 的值（要含 _oauth2_proxy_0／_oauth2_proxy_1；key 不用，'
                 '伺服器會用應用程式專用密碼自己換）。</p>')
        textarea = ('<textarea name="cookie" rows="4" {req}placeholder="貼上整串 Cookie（含 _oauth2_proxy_0／_oauth2_proxy_1）" '
                    'style="width:100%;box-sizing:border-box;margin:6px 0;border:1px solid #cbd5e1;'
                    'border-radius:6px;font-size:12px;padding:8px"></textarea>')
        if require_cookie():
            cookie_block = ('<p style="font-size:13px;margin:14px 0 0"><b>webmail Cookie</b> <b class="err">（必填）</b></p>'
                            '<p class="note">此部署的 mail 前面有 SSO 閘門，沒有它就查不到同事行程。</p>'
                            + howto + textarea.format(req="required ")
                            + '<p class="note">只需貼一次；閘門 Cookie 失效或過期時，重新連接再貼即可。</p>')
        else:
            cookie_block = ('<details><summary class="note" style="cursor:pointer">'
                            + ('選填：自己的 webmail Cookie（此部署已提供共用通行證，通常不用貼）'
                               if m2kcal.shared_gate() else '選填：webmail Cookie（要查同事行程才需要）')
                            + '</summary>'
                            + howto + textarea.format(req="")
                            + '<p class="note">閘門 Cookie 失效或過期時，重新連接再貼一次即可。</p></details>')
        return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>m2k 行事曆授權</title>
<style>body{{font-family:-apple-system,"PingFang TC",sans-serif;background:#f1f5f9;display:flex;
justify-content:center;padding-top:8vh;margin:0}}form{{background:#fff;padding:28px;border-radius:12px;
box-shadow:0 4px 16px rgba(0,0,0,.08);width:320px}}h1{{font-size:17px;margin:0 0 6px}}
p{{font-size:13px;color:#475569;margin:6px 0}}input{{width:100%;box-sizing:border-box;padding:8px;
margin:6px 0;border:1px solid #cbd5e1;border-radius:6px;font-size:14px}}
button{{width:100%;padding:10px;margin-top:10px;background:#2563eb;color:#fff;border:none;
border-radius:8px;font-size:14px;cursor:pointer}}button:disabled{{background:#94a3b8;cursor:progress}}
.err{{color:#dc2626}}.note{{font-size:11px;color:#94a3b8}}</style></head><body>
<form method="post" action="/login">
<h1>連接 m2k 行事曆</h1>
<p>請輸入 Mail2000 帳號與<b>應用程式專用密碼</b>（非登入密碼，於 webmail 設定產生）。</p>
{err}
<input type="hidden" name="txn" value="{txn}">
<input name="user" placeholder="帳號（可省略 @{DEFAULT_DOMAIN}）" autocomplete="username" required>
<input name="password" type="password" placeholder="應用程式專用密碼" autocomplete="current-password" required>
{cookie_block}
<button id="sb" type="submit">驗證並授權</button>
<p class="note">憑證只用來即時驗證並加密封入你的存取權杖，伺服器不儲存。
撤銷方式：到 webmail 撤銷該應用程式專用密碼。</p>
<p class="note">m2k-calendar v{__version__} · <a href="{SOURCE_URL}" target="_blank" rel="noopener" style="color:#94a3b8">原始碼</a></p>
</form>
<script>
document.querySelector("form").addEventListener("submit", function () {{
  var b = document.getElementById("sb");
  b.disabled = true; b.textContent = "驗證中，請稍候…（正在連線行事曆伺服器）";
}});
</script></body></html>"""

    def _completed_html(self) -> str:
        return """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>授權完成</title>
<style>body{font-family:-apple-system,"PingFang TC",sans-serif;background:#f1f5f9;display:flex;
justify-content:center;padding-top:8vh;margin:0}.card{background:#fff;padding:28px;border-radius:12px;
box-shadow:0 4px 16px rgba(0,0,0,.08);width:320px;text-align:center}h1{font-size:18px;margin:0 0 8px}
p{font-size:13px;color:#475569}</style></head><body>
<div class="card"><h1>✅ 授權完成</h1>
<p>m2k 行事曆已成功連接，可以關閉此視窗並回到應用程式。</p></div></body></html>"""

    def _index_html(self) -> str:
        mcp_url = getattr(self, "issuer", "") + "/mcp"
        return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>m2k 行事曆 MCP server</title>
<style>body{{font-family:-apple-system,"PingFang TC",sans-serif;background:#f1f5f9;display:flex;
justify-content:center;padding-top:8vh;margin:0}}.card{{background:#fff;padding:28px;border-radius:12px;
box-shadow:0 4px 16px rgba(0,0,0,.08);width:360px}}h1{{font-size:17px;margin:0 0 6px}}
p,li{{font-size:13px;color:#475569;margin:6px 0}}ol{{padding-left:18px;margin:6px 0}}
code{{background:#f1f5f9;border-radius:4px;padding:1px 5px;font-size:12px;word-break:break-all}}
.note{{font-size:11px;color:#94a3b8}}</style></head><body>
<div class="card"><h1>📅 m2k 行事曆 MCP server</h1>
<p>讓 Claude 等 AI 助理查詢和管理你的 Mail2000（m2k）行事曆。</p>
<p><b>連接方式（claude.ai）：</b></p>
<ol>
<li>設定 → 連接器（Connectors）→ 新增自訂連接器</li>
<li>貼上 <code>{mcp_url}</code></li>
<li>授權時輸入 m2k 帳號＋<b>應用程式專用密碼</b>（於 webmail 設定產生，非登入密碼）</li>
</ol>
<p><b>連接方式（ChatGPT）：</b></p>
<ol>
<li>設定 → 連接器 → 進階設定，開啟「開發者模式」</li>
<li>連接器 →「建立」→ MCP 伺服器 URL 貼上 <code>{mcp_url}</code>，驗證選 OAuth</li>
<li>授權時輸入的帳密同上</li>
</ol>
<p class="note">憑證只用來即時驗證並加密封入你的存取權杖，伺服器不儲存；
撤銷方式：到 webmail 撤銷該應用程式專用密碼。</p>
<p class="note">m2k-calendar v{__version__} · <a href="{SOURCE_URL}" target="_blank" rel="noopener" style="color:#94a3b8">原始碼</a></p>
</div></body></html>"""

    async def index_page(self, request: Request) -> Response:
        return self._page(self._index_html())

    def _page(self, html: str, status: int = 200) -> HTMLResponse:
        return HTMLResponse(html, status_code=status, headers=_SEC_HEADERS)

    async def login_page(self, request: Request) -> Response:
        txn = request.query_params.get("txn", "")
        if txn in self._done and self._done[txn] > time.time():
            return self._page(self._completed_html())
        if txn not in self._pending:
            return self._page(self._login_html(
                "", "此授權連結無效或已過期。若尚未連上，請回到用戶端重新連接。"), 400)
        return self._page(self._login_html(txn))

    async def login_submit(self, request: Request) -> Response:
        form = await request.form()
        txn = str(form.get("txn", ""))
        user = str(form.get("user", "")).strip()
        # 應用程式專用密碼不含前後空白；strip 掉複製貼上常見的殘留空白/換行
        pwd = str(form.get("password", "")).strip()
        cookie = " ".join(str(form.get("cookie", "")).split())   # 貼上常帶換行，壓成一行
        if "@" not in user:
            user += "@" + DEFAULT_DOMAIN
        if txn in self._done and self._done[txn] > time.time():
            return self._page(self._completed_html())  # 舊分頁重送：其實已完成
        entry = self._pending.get(txn)
        if not entry or entry["exp"] < time.time():
            return self._page(self._login_html(
                "", "此授權階段已失效或已過期。若尚未連上，請回到用戶端重新連接一次。"), 400)
        client_id, params = entry["cid"], entry["params"]
        gate = m2kcal.gate_cookie(cookie)
        if require_cookie() and not gate:
            # 只看格式、沒送給上游，不算一次密碼嘗試
            msg = ("此部署必須貼 webmail Cookie，欄位不能留空。" if not cookie else
                   "貼上的 Cookie 裡找不到 SSO 閘門的 _oauth2_proxy_0／_oauth2_proxy_1，"
                   "請複製 Request Headers 裡『整串』Cookie。")
            return self._page(self._login_html(txn, msg), 400)

        # 失敗節流：上游會封鎖「多次錯誤密碼」的來源 IP（即本 server 的 IP），
        # 達門檻就先在這裡擋下，不透傳給上游
        ip = self._client_ip(request)
        if self._throttled(ip):
            return self._page(self._login_html(
                "", "驗證嘗試過於頻繁，請稍後再試。"), 429)

        # 打一次 CalDAV 驗證憑證（blocking → 丟 worker thread）
        auth = (os.environ.get("M2K_URL", m2kcal.DEFAULT_URL), user, pwd)
        try:
            await anyio.to_thread.run_sync(lambda: m2kcal.connect(auth, track=False))
        except m2kcal.M2KError as e:
            rejected = isinstance(e, m2kcal.M2KAuthRejected)
            # 節流與嘗試次數照算（保護上游，不確定是不是密碼錯也一樣）；fail2ban 日誌只記上游明確回 401 的，
            # 否則 mail 伺服器暫時連不上時，同一個辦公室出口 IP 多按幾次就會被防火牆封掉
            self._record_fail(ip, log=rejected)
            entry["tries"] += 1
            if entry["tries"] >= MAX_LOGIN_TRIES:
                self._pending.pop(txn, None)
                return self._page(self._login_html(
                    "", "嘗試次數過多，此授權交易已作廢，請回到用戶端重新連接。"), 429)
            if rejected:
                return self._page(self._login_html(txn, "驗證失敗：帳號或應用程式專用密碼不正確。"), 401)
            return self._page(self._login_html(
                txn, "暫時無法向 mail 伺服器驗證（連線失敗或逾時），請稍後再試。"), 502)
        if cookie:
            # 有貼 Cookie 就順手驗一次（查自己一小段），壞的當場退回，免得連上後才發現查不到。
            # 有閘門 cookie 時走和日後呼叫相同的路：帶著它用應用程式專用密碼換 key，再查
            now = time.time()

            def check():
                ck = m2kcal.session_cookie(auth, force=True, gate=gate, track=False) if gate else cookie
                m2kcal.fetch_schedule(ck, user, dt.datetime.fromtimestamp(now),
                                      dt.datetime.fromtimestamp(now + 60))
            try:
                await anyio.to_thread.run_sync(check)
            except m2kcal.M2KError as err:
                return self._page(self._login_html(txn, f"帳密正確，但 webmail 驗證沒過（Cookie 或 webmail 登入）：{err}"), 401)
            cookie = gate or cookie     # token 只封閘門 cookie：key 短效、伺服器會自己換，不必帶進去

        # 上面等上游的時候，同一筆交易可能被另一個分頁／重送搶先完成：只讓一個發出授權碼
        if self._pending.pop(txn, None) is None:
            if txn in self._done:
                return self._page(self._completed_html())
            return self._page(self._login_html(
                "", "此授權階段已失效或已過期。若尚未連上，請回到用戶端重新連接一次。"), 400)
        code = secrets.token_urlsafe(32)
        self._codes[code] = CredAuthorizationCode(
            code=code,
            scopes=params.scopes or [SCOPE],
            expires_at=time.time() + CODE_TTL,
            client_id=client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=user,
            m2k_user=user,
            m2k_pass=pwd,
            m2k_cookie=cookie,
        )
        self._done[txn] = time.time() + DONE_TTL  # 記住已完成，舊分頁重送時給正向頁
        extra = {"code": code}
        if params.state:
            extra["state"] = params.state
        return RedirectResponse(_merge_query(str(params.redirect_uri), extra), status_code=302)

    async def load_authorization_code(self, client, authorization_code: str):
        code = self._codes.get(authorization_code)
        if not code or code.client_id != client.client_id or code.expires_at < time.time():
            return None
        return code

    async def exchange_authorization_code(self, client, authorization_code) -> OAuthToken:
        self._codes.pop(authorization_code.code, None)  # 一次性
        return self._mint(client.client_id, authorization_code.scopes,
                          authorization_code.m2k_user, authorization_code.m2k_pass,
                          authorization_code.m2k_cookie)

    # --- token 發行 / 驗證（無狀態） ---
    def _mint(self, client_id: str, scopes: list[str], user: str, pwd: str,
              cookie: str = "") -> OAuthToken:
        now = int(time.time())
        base = {"c": client_id, "s": scopes, "u": user, "p": pwd}
        if cookie:
            base["k"] = cookie
        access = self.crypto.seal({**base, "t": "a", "e": now + ACCESS_TTL})
        refresh = self.crypto.seal({**base, "t": "r", "e": now + REFRESH_TTL})
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          scope=" ".join(scopes), refresh_token=refresh)

    def _open_typed(self, token: str, typ: str) -> dict | None:
        d = self.crypto.open(token)
        if not d or d.get("t") != typ or d.get("e", 0) < time.time():
            return None
        return d

    async def load_refresh_token(self, client, refresh_token: str):
        d = self._open_typed(refresh_token, "r")
        if not d or d["c"] != client.client_id:
            return None
        return CredRefreshToken(token=refresh_token, client_id=d["c"], scopes=d["s"],
                                expires_at=d["e"], subject=d["u"],
                                m2k_user=d["u"], m2k_pass=d["p"], m2k_cookie=d.get("k", ""))

    async def exchange_refresh_token(self, client, refresh_token, scopes: list[str]) -> OAuthToken:
        if scopes and not set(scopes) <= set(refresh_token.scopes):
            raise TokenError("invalid_scope", "要求的 scope 超出原授權範圍")
        return self._mint(client.client_id, scopes or refresh_token.scopes,
                          refresh_token.m2k_user, refresh_token.m2k_pass, refresh_token.m2k_cookie)

    def diagnose_access_token(self, token: str) -> tuple[str, str]:
        """/mcp 回 401 的原因，只給日誌用：('unreadable'|'wrong-type'|'expired'|'rejected', 帳號)。
        crypto.open 不看效期，所以過期的 token 仍解得開、能指出是哪個帳號；解不開（金鑰換過、
        被竄改、格式錯）沒有帳號。"""
        d = self.crypto.open(token)
        if not d:
            return "unreadable", ""
        user = str(d.get("u") or "")
        if d.get("t") != "a":
            return "wrong-type", user
        if d.get("e", 0) < time.time():
            return "expired", user
        return "rejected", user

    async def load_access_token(self, token: str):
        d = self._open_typed(token, "a")
        if not d:
            return None
        return CredAccessToken(token=token, client_id=d["c"], scopes=d["s"],
                               expires_at=d["e"], subject=d["u"],
                               m2k_user=d["u"], m2k_pass=d["p"], m2k_cookie=d.get("k", ""))


def create(issuer: str, key_path=DEFAULT_KEY_PATH,
           clients_path=DEFAULT_CLIENTS_PATH) -> tuple[M2KOAuthProvider, AuthSettings]:
    """建立 provider 與 AuthSettings。issuer 需為用戶端可達的對外網址。"""
    provider = M2KOAuthProvider(TokenCrypto(TokenCrypto.load_key(key_path)), clients_path)
    issuer = issuer.rstrip("/")
    provider.issuer = issuer  # 首頁介紹用（組 /mcp 連接網址）
    settings = AuthSettings(
        issuer_url=AnyHttpUrl(issuer),
        resource_server_url=AnyHttpUrl(issuer + "/mcp"),
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
        required_scopes=[SCOPE],
        # token 是本模組自己鑄的，不綁 RFC 8707 resource（AccessToken.resource 為空），
        # 開啟檢查會擋掉所有 token。明講 False＝維持 1.x 行為，也免得 SDK 2.x 每次啟動警告
        validate_token_resource=False,
    )
    return provider, settings


def add_login_routes(server, provider: M2KOAuthProvider) -> None:
    server.custom_route("/", methods=["GET"])(provider.index_page)
    server.custom_route("/login", methods=["GET"])(provider.login_page)
    server.custom_route("/login", methods=["POST"])(provider.login_submit)
