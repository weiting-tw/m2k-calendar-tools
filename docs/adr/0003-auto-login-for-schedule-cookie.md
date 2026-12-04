---
status: accepted
---

# MCP 用 CalDAV 帳密自動換 webmail session，取代手動貼 Cookie

> 2026-12-04 註記：mail 前面已加 oauth2-proxy SSO 閘門，沒帶閘門 cookie 的 `/cgi-bin/login` 一律 302 → `/oauth2/start`，
> 本 ADR 的自動換法單獨使用時失效。實測（真實登入後）：**帶著 `_oauth2_proxy_0／_1` 閘門 cookie，同一個
> 帳號＋應用程式專用密碼 POST 仍換得到 `key`**，且該 `key` 與閘門 cookie 一起打排程端點正常。
> 因此現行做法：使用者手動貼**一次**閘門 cookie（ADR-0002 的 Cookie 管道，OAuth 模式封在 token 裡，
> 只留 `_oauth2_proxy*`、丟掉短效的 `key`），`key` 仍由本 ADR 的機制自動換、自動重換。
> 閘門 cookie 失效時才需重貼。部署端 `M2K_REQUIRE_COOKIE=1` 可讓 OAuth 登入頁這欄改必填。
> 進一步：閘門通行證可由部署端共用（檔案 `M2K_GATE_COOKIE_FILE`，預設 `/data/gate-cookie`），使用者免貼；
> 共用的只有通行證，每人仍用自己的應用程式專用密碼換自己的 `key`，讀寫皆為本人身分。
> 正文是 1.15.0 當時的決策，保留不改。

ADR-0002 讓查同事行程改用 webmail Cookie 透傳，但要使用者手動從瀏覽器複製、且短效常過期。
實測發現：CalDAV 用的那組帳號＋應用程式專用密碼，純 POST 到 `/cgi-bin/login`
（不需 challenge-response）即可換到 webmail session（`key` cookie），該 cookie 打排程端點正常。
因此改為：查同事行程時，若使用者沒有明確提供 Cookie，伺服器就用該請求的 CalDAV 帳密
（stdio 的 M2K_USER/M2K_PASS、HTTP 的 Basic、OAuth token 內的憑證）自動換一個，
記憶體快取約 10 分鐘、過期自動重換，不落地。手動 Cookie（M2K_COOKIE / X-M2K-Cookie /
登入頁欄位）保留為覆蓋用。

安全影響：不擴大受攻擊面。用的仍是原本就交給伺服器的那組單一用途、可撤銷的應用程式專用密碼，
不是網域主密碼；换到的 session 與該密碼同壽命，撤銷應用程式專用密碼即全部失效。

## Considered Options

- 維持手動貼 Cookie（ADR-0002）：可行但每隔數小時要重貼，體驗差。
- 用網域主密碼走 SAML／一般登入自動換：需要主密碼進伺服器、且 IdP（Microsoft Entra）
  有 MFA，等於繞過帳號安全機制，受攻擊面遠大於應用程式專用密碼，不採用。
