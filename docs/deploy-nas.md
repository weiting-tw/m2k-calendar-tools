# NAS 部署指南（Synology / 一般 Docker 主機）

把 m2k-calendar MCP server 以 **OAuth 模式**架在 NAS 上，讓同事用
claude.ai Connectors／Claude Desktop 連上，各自用自己的應用程式專用密碼授權。

```
claude.ai / Claude Desktop
        │  HTTPS (443)
        ▼
NAS 反向代理（Let's Encrypt 憑證）
        │  http://localhost:8763
        ▼
m2k-calendar 容器（--oauth）──► mail.gss.com.tw（CalDAV / IMAP）
```

## 前置條件

- NAS 有公網可達的網域（例如 Synology DDNS：`xxx.synology.me`），443 已開通
- Synology **Container Manager**（或任一 Docker 主機）
- NAS 走內網或 VPN 連得到 `mail.gss.com.tw`

## 一、部署容器

**不需要 clone**：Docker Hub 上有現成的多平台 image
（`a26007565/m2k-calendar`，支援 amd64 / arm64）。
在 NAS 上建一個資料夾放 `docker-compose.yml`：

```yaml
# docker-compose.yml
services:
  m2k-calendar:
    image: a26007565/m2k-calendar:latest
    container_name: m2k-calendar
    # issuer 必須是使用者瀏覽器與 claude.ai 都連得到的對外 HTTPS 網址
    command: ["--oauth", "--issuer", "https://m2kcal.xxx.synology.me",
              "--host", "0.0.0.0", "--port", "8763"]
    ports:
      - "8763:8763"
    volumes:
      - m2k-data:/data          # 金鑰與 client 註冊；沒掛 volume，重佈署＝全員重新授權
    restart: unless-stopped
volumes:
  m2k-data:
```

```bash
docker compose up -d
docker compose logs -f   # 應看到 Uvicorn running on http://0.0.0.0:8763
```

（Synology 也可以在 Container Manager 的「專案」直接貼上這份 compose。
想自己建 image 的話：clone 本 repo 後把 `image:` 換成 `build: .`。）

**自動拉最新版**：在同一份 compose 加一個 Watchtower 服務，每小時檢查
Docker Hub、有新版就自動拉取並重建容器（資料在 volume，不受影響）：

```yaml
  watchtower:
    image: containrrr/watchtower
    container_name: watchtower
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
    command: --interval 3600 --cleanup m2k-calendar   # 只盯 m2k-calendar，順手清舊 image
    restart: unless-stopped
```

**重要：只能單一容器/單行程。** OAuth 的進行中授權交易存在記憶體，
開多個 replica 或負載平衡會讓授權流程隨機失敗。

## 二、反向代理（Synology）

控制台 → 登入入口 → 進階 → **反向代理伺服器** → 新增：

| 欄位 | 值 |
|---|---|
| 來源 | HTTPS、`m2kcal.xxx.synology.me`、443 |
| 目的地 | HTTP、`localhost`、8763 |

再到「自訂標頭」點 **新增 → WebSocket**（自動加 Upgrade/Connection 標頭），
「進階設定」把 **Proxy 逾時調大（如 3600 秒）**——MCP 用長連線（SSE），
預設 60 秒逾時會造成用一用斷線。

憑證：控制台 → 安全性 → 憑證 → 為該網域申請 **Let's Encrypt**，
並在「設定」把該反向代理綁定此憑證。

防火牆只需對外開 443；8763 不要直接對公網。

## 三、使用者連接

- **claude.ai（網頁/手機）**：設定 → Connectors → 新增自訂連接器 →
  URL 填 `https://m2kcal.xxx.synology.me/mcp` → 依畫面完成授權
  （輸入 m2k 帳號＋**應用程式專用密碼**，於 webmail 設定產生）。
- **Claude Desktop**（`claude_desktop_config.json`）：
  ```json
  "m2k-calendar": {
    "command": "npx",
    "args": ["-y", "mcp-remote@0.1.37", "https://m2kcal.xxx.synology.me/mcp"]
  }
  ```
  注意 Desktop 有 60 秒初始化逾時：首次授權建議先在終端機跑一次
  `npx -y mcp-remote@0.1.37 https://.../mcp` 完成登入（token 會快取），
  再重啟 Desktop。

## 四、維運

| 事項 | 做法 |
|---|---|
| 更新版本（手動） | `docker compose pull && docker compose up -d`；或 Container Manager → 映像檔 → 更新後，到專案「建置」重建 |
| 更新版本（自動） | compose 加 Watchtower（見下），或 DSM 任務排程表定時跑上面那行 |
| 備份 | 備 `m2k-data` volume（含 `bridge-key`：遺失＝全員 token 失效、需重新授權） |
| 全面撤銷 | 刪掉 volume 裡的 `bridge-key` 後重啟（換金鑰＝所有已發 token 立即失效） |
| 個人撤銷 | 使用者到 webmail 撤銷該應用程式專用密碼即可 |
| 看記錄 | `docker compose logs -f`（uvicorn access log） |
| （選配）共用閘門通行證 | mail 前面有 SSO 閘門時，把管理者已登入瀏覽器的整串 Cookie（DevTools → Network → Request Headers → Cookie）存進 volume 的 `gate-cookie`（容器內 `/data/gate-cookie`，`M2K_GATE_COOKIE_FILE` 可改），擁有者設容器使用者（UID 10001）、權限 600。伺服器只取其中的 `_oauth2_proxy*`，每人仍用自己的應用程式專用密碼換自己的 key，所以不用每個人貼 Cookie。更新＝覆寫檔案（或寫新檔再 `mv` 蓋過去），立即生效、不必重啟。只對 OAuth 登入的使用者生效，HTTP（Basic）模式不套用。失效時日誌出現 `m2k-shared-gate-rejected`，使用者會看到「請通知管理者更新」；檔案讀不了（權限不對、不是文字檔）會有 `m2k-shared-gate-unreadable`，沒有閘門 cookie 則是 `m2k-shared-gate-unusable`；瀏覽器端效期標示 7 天，實際請以日誌為準。有這個檔案時下一列的 `M2K_REQUIRE_COOKIE` 不生效 |
| （選配）OAuth 登入頁的 webmail Cookie 必填 | 環境變數 `M2K_REQUIRE_COOKIE=1`（`true`／`yes`／`on` 亦可）。mail 前面有 SSO 閘門的部署用：使用者連接時必須貼含 `_oauth2_proxy_*` 的 Cookie，否則查同事行程一律被閘門擋；沒貼或貼的沒有閘門 cookie 會在登入頁當場退回。不設＝選填。改了要重建容器 |
| （選配）全公司人名搜尋 | webmail 匯出公司通訊錄 CSV/vCard 放進容器可讀路徑，環境變數 `M2K_DIRECTORY_FILE` 指向它 |


### 共用通行證到期時：半自動重拿

共用閘門通行證的瀏覽器端效期是 7 天，閘門不會重發 Cookie（實測多個端點都沒有 Set-Cookie），到期必須重新登入 SSO，
而 SSO 要在手機 Authenticator 輸入畫面上的數字，只能本人做。`scripts/renew_gate_cookie.py` 把其餘步驟自動化：
開拋棄式瀏覽器（用完整個刪掉、不留 SSO 登入狀態）→ 自動填帳號並印出數字 → 你在手機核准 → 取出 `_oauth2_proxy*` →
先驗證閘門認它（`/oauth2/auth` 回 202）才寫進容器的 `/data/gate-cookie`（先寫暫存檔、核對雜湊、保留舊檔，
從伺服器出口再驗一次，失敗就還原）。通行證只在記憶體傳遞，本機不落檔、不印值。

```
pip install playwright requests && playwright install chromium     # 一次性
export M2K_MAIL_HOST=<webmail 主機>  M2K_NAS_SSH="<ssh 參數，例如 -p 22 user@nas>"  SMTP_USERNAME=<SSO 帳號>
python3 scripts/renew_gate_cookie.py --dry-run     # 只取得並驗證，不寫伺服器
python3 scripts/renew_gate_cookie.py               # 正式覆寫
```

建議在到期前（約每 5 天）跑一次，不要等使用者看到「請通知管理者更新」。

### 共用通行證到期時：全自動重拿（密碼＋TOTP，無人值守）

**這是刻意的風險取捨，不是預設路徑**：把密碼與 MFA 金鑰放在同一處，等於把帳號的第二因素繞過；
只有在部署方（oauth2-proxy／Entra SSO）不支援 offline_access 或其他可自動化授權方式、確定要接受
這個風險時才做。一般情況請用上面的半自動重拿。

架構：獨立的 sidecar 容器（`docker/renew/`），與對外服務的 m2k-calendar 主容器分開。只有這個容器
拿得到解密金鑰（環境變數），加密檔放它專屬的 `/secret` volume；主容器完全不知道密碼或 TOTP 金鑰的
存在，只共用 `/data`（sidecar 只往裡面寫通行證本身）。絕不印出密碼、TOTP 金鑰、算出的驗證碼、
Cookie 內容，日誌只留分類後的失敗原因（`m2k-auto-renew-ok` / `m2k-auto-renew-fail stage=... reason=...`）。
sidecar 的容器使用者刻意與主容器同為 UID 10001：共用的 `/data/gate-cookie` 是主容器使用者建的、權限 600，換成別的 UID 會寫不進去（`PermissionError`）。

重拿時機像憑證 renew：只在「快到期」時才登入。每次登入成功，sidecar 都把通行證的到期時間記進
`M2K_EXPIRY_FILE`（只有一個 epoch 數字，不含機密）；之後每個檢查週期只比對時間，離到期還遠就什麼都不做
（`m2k-auto-renew-skip reason=not_due`），進入到期前 `M2K_RENEW_MARGIN_HOURS`（預設 24 小時）才登入換新的，
舊的在真的失效前就已被取代，不會有空窗。另外每次檢查也會打一次 `/oauth2/auth` 確認現有通行證還被認
（不涉及登入）；記錄的到期時間不準、或通行證被提前撤銷時，靠這一步補救。
這樣自動化登入的頻率貼著通行證實際的 7 天效期，不會因為固定排程硬重拿而白白增加短時間重複登入的次數
——這正是 Entra ID Protection 判斷風險登入的訊號之一。剛部署、還沒有到期記錄時，第一輪會登入一次把記錄建起來。
網路暫時不通時不會因此去登入（檢查查不到就當作還有效，下一輪再查）；登入拿到的 cookie 若沒帶到期時間，改用 7 天的保守估計寫入記錄（日誌 `m2k-auto-renew-warn stage=expiry`），不然每個檢查週期都會重新登入。

```
# 1. 在你自己的電腦上（不是 NAS）封存帳密＋TOTP 金鑰，全程 getpass 隱藏輸入
python3 scripts/seal_renew_secret.py --out /path/to/local/renew
# 產生 renew.enc（密文）與 renew.key（解密金鑰），兩個分開存放

# 2. 取得 sidecar image（CI 隨主 image 同版號發佈，不含任何機密）
docker pull a26007565/m2k-gate-renew:latest      # 要固定版本就用 :1.26.0 之類的版號 tag
# 想自己從原始碼建置：docker build -f docker/renew/Dockerfile -t a26007565/m2k-gate-renew .（context 是 repo 根目錄）

# 3. 把 renew.enc 放到 NAS 的專屬 volume（例如 m2k-renew-secret:/secret/renew.enc），
#    renew.key 的內容設進容器環境變數 M2K_RENEW_KEY（不要放進 /data 或任何 volume 檔案）
docker run -d --name m2k-gate-renew \
  -e M2K_MAIL_HOST=<webmail 主機> \
  -e M2K_RENEW_KEY=<renew.key 的內容> \
  -v m2k-renew-secret:/secret \
  -v m2k-data:/data \
  a26007565/m2k-gate-renew:latest
```

環境變數（見 `scripts/auto_renew_gate_cookie.py` 檔頭）：`M2K_MAIL_HOST`（必填）、`M2K_RENEW_KEY`（必填）、
`M2K_SECRET_FILE`（預設 `/secret/renew.enc`）、`M2K_GATE_FILE`（預設 `/data/gate-cookie`）、
`M2K_EXPIRY_FILE`（預設 `/secret/renew-expiry`，放在 sidecar 專屬 volume，必須可寫，不能寫會在啟動時直接結束）、
`M2K_RENEW_MARGIN_HOURS`（預設 24，到期前多久開始換；要大於檢查間隔）、
`M2K_RENEW_CHECK_INTERVAL_HOURS`（預設 6，多久檢查一次；檢查本身不涉及登入）、
`M2K_RENEW_RUN_ONCE`（真值只跑一次，手動測試或外部排程器用）。

#### 帳號有通行金鑰（passkey）時

帳號登記了通行金鑰後，Entra 對支援 WebAuthn 的瀏覽器會先顯示「臉部、指紋、PIN 或安全性金鑰」，送出帳號後不給密碼欄；
容器裡沒有金鑰裝置，那一頁會一直停著（`login.microsoft.com/…/bridge/fido`），舊版會因此找不到密碼欄而失敗，
與密碼對不對無關。1.27.0 起 sidecar 的瀏覽器不對頁面提供 WebAuthn，Entra 就退回一般的「Enter password」頁
（容器實測：送出信箱後 `input[name=passwd]` 出現）。這只影響 sidecar 內的瀏覽器，不影響你自己的帳號與其他裝置。

#### 失敗保護（四種模式共通）

自動登入失敗時最怕的是無限重試：密碼被改掉卻沒人發現，每個檢查週期都用舊密碼登入，會觸發帳號鎖定與風險登入。
所以：

- 連續失敗 3 次就**暫停**（日誌 `m2k-auto-renew-skip reason=paused_after_failures`），次數存在 `M2K_EXPIRY_FILE.fails`，
  `docker restart` 不會歸零；處理好原因後執行 `docker exec m2k-gate-renew python3 scripts/auto_renew_gate_cookie.py --reset-failures` 才恢復。
- 每次登入前先把這一次記成一次失敗，成功才歸零。所以登入途中容器被砍、被重啟、程式丟出沒預期的例外，都不會讓
  上限與冷卻失效。失敗紀錄寫不進去就不登入（`reason=state_unwritable`）；紀錄檔內容壞掉視為已暫停。
- 偵測到密碼錯誤（`stage=login reason=wrong_password`）一次就暫停，不等第 3 次。這個判斷依登入頁的錯誤訊息元素，
  尚未在實機驗證過；抓不到時 totp 會以 `stage=mfa reason=timeout`、approval／passwordless 會以
  `stage=mfa reason=no_number_shown` 或 `approval_timeout` 等一般失敗計次，同樣最多 3 次；passkey 模式若 Entra 不接受金鑰
  （金鑰被刪、停用，或畫面流程跟預期不同）會以 `stage=login reason=passkey_not_accepted` 失敗並照一般失敗計次（passkey 模式從不填密碼，
  重試不會鎖帳號，所以不像 `wrong_password` 一次就暫停）。
- 失敗後至少隔 12 小時才再試（`reason=retry_wait`），不論檢查間隔設多短。
- **網路類失敗不計次**：還沒走到送出帳密就失敗的（連不上 SSO、頁面載入逾時，`stage=login` 的 `TimeoutError`／`Error`），
  下個檢查週期（預設 6 小時）再試，不用等 12 小時、也不會讓 totp 部署因為一次斷網就永久暫停。
- 這是對 totp 模式**新增**的行為（1.26.0 是無限重試）：連續 3 次帳密或 MFA 類失敗後會停下來，要自己處理。
- 有設 Telegram 時，失敗、暫停、成功都會傳通知（只含 stage／reason，不含任何機密）。

### 軟體通行金鑰（passkey）模式：不要密碼、不用手機核准

`M2K_RENEW_MODE=passkey`：封存檔放的是帳號與**一把軟體通行金鑰**，不放密碼、不放 TOTP 金鑰。通行金鑰是一組金鑰對，
Entra 只存公鑰；sidecar 的 Chromium 用 DevTools 的虛擬 authenticator（`WebAuthn.addVirtualAuthenticator`）載入同一把私鑰，
由它簽署 Entra 的挑戰，所以登入全程無人：不輸入密碼（密碼定期到期、換新密碼時不必重新封存）、手機不會跳核准、不需要
Telegram 也不限制時段。適合帳號可以登記通行金鑰、但手機登入（無密碼）走不通的情形。

```
# 1. 在你自己的電腦上註冊並封存（會開一個瀏覽器視窗，掛著虛擬 authenticator）
python3 scripts/register_gate_passkey.py --out /path/to/local/renew-passkey
#    在視窗裡登入 → 安全性資訊 → 新增登入方法 → 通行金鑰（選「臉部、指紋、PIN 或安全性金鑰」那一項）→ 完成後回終端機按 Enter
#    產生 renew-passkey.enc（密文）與 renew-passkey.key（解密金鑰），兩個分開存放，權限 600

# 2. 把 renew-passkey.enc 放進 sidecar 專屬 volume（檔名要對上 M2K_SECRET_FILE，預設 /secret/renew.enc，
#    擁有者為容器使用者 UID 10001、權限 600，因為登入後會把前進的簽章計數封回這個檔）；
#    解密金鑰放進一個 600 權限的 env 檔（不要直接寫在指令列，會留在 shell history 與 docker inspect）：
#    執行下一行後貼上「M2K_RENEW_KEY=<renew-passkey.key 的內容>」、換行、按 Ctrl-D
( umask 077; cat > renew.env )

# 3. 先試一次但不寫通行證（真的登入一次）。先做這一步、再起常駐容器：兩個同時登入時，後來的那個會拿不到鎖（reason=busy）
docker run --rm --env-file renew.env \
  -e M2K_MAIL_HOST=<webmail 主機> -e M2K_RENEW_MODE=passkey \
  -v m2k-renew-secret:/secret -v m2k-data:/data \
  a26007565/m2k-gate-renew:latest --dry-run

# 4. 成功後再起常駐容器，用完就刪掉 env 檔
docker run -d --name m2k-gate-renew --restart unless-stopped --env-file renew.env \
  -e M2K_MAIL_HOST=<webmail 主機> -e M2K_RENEW_MODE=passkey \
  -v m2k-renew-secret:/secret -v m2k-data:/data \
  a26007565/m2k-gate-renew:latest
rm renew.env
```

行為與限制：

- **簽章計數會前進**：每次登入，金鑰裡的簽章計數都會增加（一次登入可能不只加 1）。sidecar 登入結束時把新的計數封回 `renew.enc`（先寫備份、讀回
  核對、對不上就還原，寫入前先 fsync）；寫不進去只記警告（`stage=reseal`，有設 Telegram 也會通知），登入照算成功。
  Entra 是否要求計數遞增**沒有實測**，這是保險做法；因此**不要保留舊的 `.enc` 副本**，那是過期的計數，也不要在登入進行中
  （約 10 秒）停掉容器，否則這一次前進的計數不會封回去。註冊完部署好之後，本機的 `renew-passkey.*` 請刪除或移進密碼管理器。
- 同一時間只有一份登入能跑（鎖檔 `/secret/renew.enc.lock`）；拿不到鎖會是 `stage=secret reason=busy`，不計入連續失敗。
- **誰拿到封存檔加解密金鑰，就等於拿到一個完整、獨立的 Entra 登入方式**（不只閘門通行證，也不需要你的密碼與手機），
  風險比 totp 模式更大。所以 `M2K_RENEW_KEY` 只給 sidecar 容器、`.enc` 只放專屬 volume，不進 `/data`、不進映像、不進版本控制。
- **撤銷**：到 Microsoft「安全性資訊」頁刪掉那把通行金鑰，之後用它的登入就會失敗（sidecar 通常以 `passkey_not_accepted` 失敗，
  連續 3 次後暫停；畫面不同時也可能是 `passkey_timeout`）。**已經發出的閘門通行證不會因此失效**，要等它自己到期；
  要立刻讓它失效得另外處理（例如撤銷該帳號的登入工作階段）。
- 帳號若有其他登入方式（密碼、Authenticator），不受影響；組織若禁止新增或限制通行金鑰類型（例如只允許特定硬體），註冊
  那一步就會失敗，這時請改用 totp 或 approval 模式。
- 不傳預告、不限制時段，預設提早 24 小時開始換；Telegram 選填，設了只用來通知成功／失敗／暫停。
- 登入結果（`m2k-auto-renew-ok`）與失敗保護（暫停、冷卻、`--reset-failures`）跟其他模式相同。

### 改用 Telegram 數字核准（不存 TOTP 金鑰）

`M2K_RENEW_MODE=approval`：封存檔只放帳號與密碼，**NAS 上不存 TOTP 金鑰**。登入走到 Entra 的「核准登入要求」畫面時，
sidecar 把畫面上的數字、哪個服務在要求登入、通行證何時到期，用 Telegram 傳給你，你看過內容後在手機
Authenticator 輸入該數字。核准的是 Entra 自己的授權，Telegram 只負責「告訴你是誰在要」，sidecar 只對 Telegram
**出站**（Bot 發訊息），不接收任何指令。

**已知限制（程式面確定、容器內尚未重現）**：approval 只會等數字出現，不會代為選擇驗證方式。若送出密碼後 Entra 先出現
「驗證身分識別」的方式選單（列出通行金鑰、Authenticator 通知、驗證碼等；在有 WebAuthn 的桌面瀏覽器實際看過），數字要點了
Authenticator 通知才會出現，approval 會一直等不到而以 `stage=mfa reason=no_number_shown` 失敗。帳號有這個選單時請改用 passkey 模式
（或先用 `--dry-run` 確認你的帳號走得通）。

因為要有人在場，approval 模式多了這些行為：

- **預告**：每次登入前先傳一則預告（哪個服務、通行證剩多久），約 60 秒後才開始登入。預告傳不出去就不登入
  （`reason=telegram_unreachable`，不算失敗），避免手機跳出一則你根本看不到內容的核准。
- **只在白天要求**：`M2K_RENEW_ACTIVE_HOURS`（預設 `09:00-21:00`，時區看 `TZ`，例如 `TZ=Asia/Taipei`，沒設就是 UTC；
  不支援跨午夜；設空字串＝不限制）。時段外只記 `reason=outside_active_hours`，不傳任何訊息。
- **提早 48 小時開始問**（`M2K_RENEW_MARGIN_HOURS` 預設值，totp 模式是 24），到期前至少會遇到兩個白天。
- **等你核准的時間**：`M2K_RENEW_APPROVAL_TIMEOUT_SECONDS`（預設 180）。Entra 自己的核准時限沒有實測過；
  成功時日誌的 `login_s=` 是從開始登入到取得通行證的秒數，可以用來判斷這個值夠不夠。
- Entra 重送數字時（數字變了）會再傳一則新的；sidecar 不會自己去按「重送」或切換驗證方式。

```
# 封存時 TOTP 金鑰那一欄直接按 Enter 留空，只封存帳號與密碼
python3 scripts/seal_renew_secret.py --out /path/to/local/renew

docker run -d --name m2k-gate-renew \
  -e M2K_MAIL_HOST=<webmail 主機> \
  -e M2K_RENEW_KEY=<renew.key 的內容> \
  -e M2K_RENEW_MODE=approval \
  -e M2K_TELEGRAM_BOT_TOKEN=<BotFather 給的 token> \
  -e M2K_TELEGRAM_CHAT_ID=<你的 chat id> \
  -e TZ=Asia/Taipei \
  -v m2k-renew-secret:/secret -v m2k-data:/data \
  a26007565/m2k-gate-renew:latest

# 先確認 Telegram 收得到（只傳一則訊息，不登入）
docker exec m2k-gate-renew python3 scripts/auto_renew_gate_cookie.py --notify-test
# 真的登入一次但不寫通行證（手機會跳核准）
docker exec m2k-gate-renew python3 scripts/auto_renew_gate_cookie.py --dry-run
```

**這個模式的限制要知道**：bot token 與密碼放在同一個容器，兩個一起外洩的人可以自己發起登入，還能用同一個 bot 傳出
看起來正常的預告與數字，所以**預告不是身分證明**。核准前請確認：通行證確實快到期、你剛好在等這次重拿；
有疑慮就拒絕，下一輪還會再問。

幾個小細節：白天時段只在開始前檢查一次，時段結束前一刻開始的那次，核准可能晚幾分鐘；不要在常駐容器運作時另外
執行 `--dry-run`（會同時有兩個登入、手機跳兩個數字）。
它比存 TOTP 金鑰安全的地方在於：外洩後攻擊者仍然需要你親手輸入數字才能登入。

### 無密碼模式（連密碼都不存）

**先確認帳號真的有這條路**：帳號有啟用 Authenticator 的「手機登入」時（在 SSO 登入頁輸入 email 後，**不問密碼**、直接出現一個數字
要你在手機輸入）才適用。2026-12-15 對一個帳號實測，登入頁的「選擇登入方式」只有通行金鑰與密碼兩項、沒有 Authenticator 核准，
這個模式在那個帳號會以 `password_required` 暫停；這種帳號請改用 approval 模式。

帳號可以走手機登入時，用 `M2K_RENEW_MODE=passwordless`：流程與 approval 相同，但 NAS 上沒有密碼、沒有 TOTP 金鑰，**也不需要加密封存檔與
`M2K_RENEW_KEY`**——帳號 email 不是機密，直接用環境變數 `M2K_RENEW_EMAIL` 給；唯一的機密只剩 Telegram bot token（本來就是環境變數）。
密碼之後怎麼換都不影響這個容器。

```
docker run -d --name m2k-gate-renew \
  -e M2K_MAIL_HOST=<webmail 主機> \
  -e M2K_RENEW_MODE=passwordless \
  -e M2K_RENEW_EMAIL=<SSO 帳號> \
  -e M2K_TELEGRAM_BOT_TOKEN=<BotFather 給的 token> \
  -e M2K_TELEGRAM_CHAT_ID=<你的 chat id> \
  -e TZ=Asia/Taipei \
  -v m2k-renew-secret:/secret -v m2k-data:/data \
  a26007565/m2k-gate-renew:latest
```

`/secret` volume 仍然需要（放到期時間與失敗次數，不含機密）。預告、白天時段、提早 48 小時、失敗保護與 approval 模式完全相同。

**風險比 approval 模式更明確**：email 不是機密，所以只要 bot token 外洩，攻擊者就能自己發起無密碼登入，並用你信任的 bot 傳出
預告與數字；你核准的話，他拿到的是完整的 Entra 登入，不只是閘門通行證。請把 token 當成登入憑證保管，核准前一樣先確認
這次是你預期的重拿。

**先確認帳號真的是無密碼**：用 `python3 scripts/renew_gate_cookie.py --dry-run`（半自動，只填 email）能出現數字，就代表這個帳號可以。
若登入頁仍要求密碼，容器會以 `stage=login reason=password_required` 失敗並直接暫停（重試沒有意義），這時請改用 approval 模式。
無密碼登入頁的實際行為、以及 Entra 的核准時限，都還沒有在這個容器上實機驗證過，第一次請先跑 `--dry-run`。

## 五、安全注意事項

- 伺服器**不儲存任何帳密**：憑證加密封在 token 內、每請求解密 pass-through。
- **會議邀請由 webmail 伺服器寄**：book/update_event/delete_event 走原生 API，
  有與會者就由伺服器寫進對方行事曆並寄通知（以使用者自己的身分）——這是讓對方行事曆
  出現會議的唯一方式，沒有開關。respond_event 的 iMIP 回覆信只在使用者明確要求
  （`notify=true`）時才寄。舊版 compose 若還留著 `M2K_DISABLE_NOTIFY`，已無作用，可以刪掉。
- 內建防護：`/login` 同一授權交易錯 5 次作廢、動態註冊 client 有上限（超過淘汰最舊）、
  聯絡人快取有 TTL 與數量上限。
- **內建失敗節流（重要）**：Mail2000 會把「短時間多次錯誤密碼」的來源 IP
  在防火牆層整個封鎖——對上游而言 NAS 是單一 IP，被封＝**全部使用者一起斷線**。
  bridge 因此內建兩層防護：同一來源 IP 15 分鐘失敗 8 次、或全 server 15 分鐘
  失敗 20 次，就直接回 429 不再透傳給上游（成功登入不受限）。

### 憑證失效保護與診斷日誌（看得出「是誰」）

一個人的應用程式專用密碼被撤銷或過期後，他的 token 在到期前（最長 30 天）每次呼叫工具都會再
送一次錯誤密碼給上游，可能讓 NAS 的 IP 被封、全員斷線。所以同一組憑證**連續被上游回 401 兩次**，
就暫停送出約 15 分鐘（到期只讓一個呼叫去試探，成功即解除；試探逾時或遇到 403 這類沒結論的結果則放掉、讓下一個呼叫再試；換新密碼重新授權則立刻解除），工具回錯誤說明、
不送上游。只算 401——403、逾時、連線錯誤、被導去 SSO 都不算，免得把 IP 被擋誤認成某人密碼失效。

**保護範圍的限制**（照實說，不要以為萬無一失）：
- 工具是並行執行的，**偵測到失效之前**同時進來的呼叫會一起送出去（最多多送幾次，之後才被擋）。
- 會記錄失敗並被擋的是用應用程式專用密碼連 **CalDAV、IMAP、CardDAV（公司通訊錄）** 的呼叫，一個失敗全部一起擋；
  `find_group`、`book`、`update_event` 讀通訊錄被拒後會立刻回錯誤，不再逐一送子部門、也不繼續往 webmail 與 CalDAV 送。
  IMAP 的判斷：先看 RFC 5530 回應碼（`AUTHENTICATIONFAILED`、`EXPIRED` 算；`UNAVAILABLE`、`AUTHORIZATIONFAILED`、`LIMIT`、`INUSE` 等不算）；
  沒有回應碼時，Mail2000 的措辭未知，寧可多算——只排除連線中斷、BAD、狀態錯誤、明講暫時性問題的。
  **已知風險**：沒有回應碼、又不像暫時性的 NO（例如帳號沒開 IMAP）會被誤算成密碼失效，該使用者所有工具暫停 15 分鐘，
  訊息還說密碼可能被撤銷。看到 `via=imap detail=…` 其實不是密碼問題，就要改 `m2kcal._imap_login_counts`。`others_agenda`、`find_room_slots`
  等只打 webmail 排程端點的工具不在其中，不會被標記；它們靠「webmail 登入失敗快取 120 秒」（以帳號＋密碼為單位，
  別人亂猜密碼不會連累本人）限制每次呼叫都重送密碼，連線錯誤因為密碼根本沒送出所以不快取。
- OAuth 登入頁（`/login`）驗證帳密**不計入**這個保護，它有自己的節流與 `auth.log`。
- 這是減少一個人的失效密碼連累全員的機會，**不保證**不會被上游封 IP，也不會解除已發生的封鎖或 SSO 閘門。

事件寫到容器 stdout（`docker compose logs`），**不寫** `auth.log`（那份給 fail2ban 解析）。
密碼與 token 不會出現在日誌：

| 日誌行 | 意義 |
|---|---|
| `m2k-mcp-401 reason=expired user=… ip=… method=…` | `/mcp` 被拒：access token 過期（1 小時；多半用戶端會自己換新，沒換才需要重新連接） |
| `m2k-mcp-401 reason=unreadable user=- …` | token 解不開：金鑰換過（volume 遺失／重佈署沒掛 `/data`）或格式錯，**全員會同時出現** |
| `m2k-mcp-401 reason=missing …` | 沒帶 token（正在探索授權，或用戶端未登入）。本機健康檢查（每 30 秒的 `GET /mcp 401`）不記 |
| `m2k-upstream-auth-fail user=… consecutive=N via=…` | 工具呼叫帶著某個 token 內的帳號與密碼去上游，被回 401。`via=caldav\|imap\|carddav` 是哪個協定回的（三者共用一個計數）；`via=imap` 另帶 `detail=`＝上游的拒絕原文（已解碼，上游若回顯密碼會被遮掉），用來確認「IMAP LOGIN 被回 NO 一律算帳密被拒」這個假設對不對（Mail2000 的措辭未知；若看到 detail 其實不是密碼問題，要回頭改 `_imap_login` 的分類）。`/login` 頁輸錯密碼不會產生這行（那邊只寫 `auth.log`），所以 OAuth 模式下這行指的就是「某人的 token 帶著失效密碼」。HTTP（Basic）模式下任何人都能帶假帳密產生這行，不能當證據 |
| `m2k-upstream-auth-blocked user=… resume_in=Nm` | 該帳號已被暫停送出，N 分鐘後試探一次。**只會在工具呼叫時出現**，所以這行才是「誰的 token 帶著失效密碼」 |

讀法：
- **同一時間很多帳號一起失敗**，問題在上游（IP 被鎖、SSO 閘門），不是個別密碼。
- 每個使用者每小時一行 `reason=expired` 是正常的（access token 效期 1 小時，用戶端換新前會被拒一次）。

`ip=` 取自 `X-Forwarded-For`（沒有則用連線來源）；uvicorn 自己的 access log 在代理後面只會是 `172.18.0.1`。
`X-Forwarded-For` 用戶端可以自己帶，**建議設 `M2K_TRUSTED_PROXY_HOPS`＝前面的反向代理層數**（只有 Synology 反向代理就是 `1`）：
設了之後只取代理自己補上的那一格，用戶端塞在前面的偽造值不會被拿去當 IP（`/login` 每個 IP 的節流、fail2ban 日誌、401 日誌都用它）。
沒設時沿用舊行為取最左邊一格。取到的不是合法 IP 時一律改用連線來源。
帳號與 IP 都是外部輸入，寫進日誌前會把空白、換行、`=` 等字元換成 `?`，無法偽造出別的欄位或別行。

### 搭配 fail2ban 在防火牆層封鎖攻擊來源（選配）

驗證失敗會以固定格式寫入 `/data/auth.log`（`M2K_AUTH_LOG` 可改），
內含真實來源 IP（取自 X-Forwarded-For）：

```
2026-07-09 12:00:00 m2k-login-fail ip=1.2.3.4
```

若 NAS 已跑 fail2ban（如 crazymax/fail2ban）：

1. m2k 的 compose 把 volume 改成 bind mount 讓 fail2ban 讀得到：
   `- ./m2k-data:/data`，並在 fail2ban 容器加 `- ./m2k-data:/var/log/m2k:ro`。
   **權限**：容器以 UID 10001 執行，bind mount 目錄要先
   `sudo chown -R 10001:10001 ./m2k-data`，否則金鑰與日誌都寫不進去
   （寫入失敗會在容器 log 印一次警告）。
   日誌會**自我輪替**（超過 5MB 換檔保留一份 `auth.log.1`），不會無限成長。
2. `filter.d/m2k-login.conf`：
   ```ini
   [Definition]
   failregex = m2k-login-fail ip=<HOST>$
   datepattern = ^%%Y-%%m-%%d %%H:%%M:%%S
   ```
3. `jail.d/m2k-login.conf`：
   ```ini
   [m2k-login]
   enabled = true
   filter = m2k-login
   logpath = /var/log/m2k/auth.log
   port = http,https
   maxretry = 5
   findtime = 15m
   bantime = 1h
   ```

（入口是主機上的反向代理，fail2ban 用 INPUT chain ban 來源 IP 即可生效。）
