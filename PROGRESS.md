# m2k 行事曆工具組 — 進度與待辦

最後更新：2026-12-20（1.28.2：安全與效能 review 的修正）

## 2026-12-20 MCP SDK 升到 2.4.x
- `requirements.txt` 的 `mcp[cli]` 從 `~=2.3.0` 改成 `~=2.4.0`（README 的安裝指令一起改）。
  用 2.4.0 跑過 `test_m2k.py`、`test_oauth.py`、`smoke_mcp.py` 全過。下次發版才會進正式站。

## 2026-12-20 套件更新：行事曆 UI 的建置工具補安全修正
- `apps/calendar`：vite 8.3.5 → 8.4.4、cross-spawn 7.0.6 → 7.1.2（`npm audit` 兩個 critical 歸零；
  都是建置工具，漏洞在 dev server 與 Windows 上啟動子程序，不在出貨的 UI 裡），其餘照 package.json 範圍內更新
  （ext-apps 1.7.5、vite-plugin-singlefile 2.3.4）。`dist/calendar.html` 重新建置。
- Python 相依 `pip-audit` 無已知漏洞。待決定的大版本：
  ext-apps 2.x、TypeScript 7、jsdom 31、base image Python 3.12 → 3.13。

## 2026-12-20 發版 1.28.2
- 包含下面幾筆（#50–#53）：來源 IP 只信自家代理、登入頁跳脫、同一組憑證並行登入只送一次、
  同事行程並行查、stdio 沒設帳密時明講。CI 會發佈 `m2k-calendar:1.28.2` 與 `m2k-gate-renew:1.28.2`（兩個都會更新 `:latest`）。
- `M2K_TRUSTED_PROXY_HOPS` 預設不設、行為不變；NAS 上要另外加才會生效。

## 2026-12-20 stdio 模式沒設帳密時明講，不跑互動輸入
- `m2kcal.creds()`：不是在終端機執行、又沒設 `M2K_USER`／`M2K_PASS` 時丟 M2KError 說要設。
  原本會呼叫 `input()`，在 stdio 模式的 MCP server 裡會吃掉用戶端送來的協定訊息、server 卡住。
  CLI 在終端機執行時照舊互動詢問。測試在 `tests/test_m2k.py` 第 47 段。

## 2026-12-20 效能：同事行程、共同空檔、與會者健檢改成同時查幾位
- 新增 `m2kcal.run_parallel`（`m2k_core`）：最多 `SCHED_WORKERS`＝6 個請求同時打排程端點。
  查 30 位同事、驗 80 位與會者原本是一個一個來，現在約快 6 倍；warning（note）會搬回呼叫端。
- session 過期時一樣只重換一次，改成只重查過期的那幾位。測試在 `tests/test_m2k.py` 第 46 段。

## 2026-12-20 同一組憑證並行登入只送一次
- `m2k_webmail.session_cookie`：同一組憑證同時沒命中快取時，後到的呼叫等前一個登入的結果，不再各自 POST 密碼。
  密碼錯時尤其要緊：並行的工具呼叫原本會一口氣送出好幾次錯誤密碼。
- session 快取超過 1000 筆時清掉過期項目（原本只增不減）。測試在 `tests/test_m2k.py` 第 45 段。

## 2026-12-20 安全：來源 IP 只信自家代理、登入頁錯誤訊息跳脫
- 新增 `M2K_TRUSTED_PROXY_HOPS`：設成反向代理層數後，`/login` 節流、fail2ban 日誌、401 日誌只取代理補上的那一格 IP；
  沒設時沿用舊行為。取到的不是合法 IP 時一律改用連線來源，fail2ban 日誌也再過濾一次欄位。
- `/login` 的錯誤訊息與 txn 一律 HTML 跳脫（訊息可能帶上游回來的內容）。測試在 `tests/test_oauth.py` 9b、9c。
- 部署端待辦：NAS 的 m2k-calendar 加 `M2K_TRUSTED_PROXY_HOPS=1`（只有 Synology 反向代理一層時）。

## 2026-12-19 發版 1.28.1
- 包含下面幾筆（#42–#48）：容器裡查詢區間晚 8 小時、HTTP 模式依使用者快取的 key、review 找到的小 bug，
  以及錯誤類別與拆檔的重構。CI 會發佈 `m2k-calendar:1.28.1` 與 `m2k-gate-renew:1.28.1`（兩個都會更新 `:latest`）。

## 2026-12-19 修正：容器裡查行程的時間區間晚 8 小時
- 程式把 naive 時間當台北時間，但 caldav 把 naive 時間當系統時區換 UTC；主服務容器沒設 TZ（預設 UTC），
  查詢區間整個晚 8 小時，`now()`／`today()` 也差 8 小時。新增 `m2kcal.use_site_timezone()`，MCP server 與 CLI 入口先呼叫
  （沒設 TZ 才補台北，明確設了就照用）；Dockerfile 也設 `TZ=Asia/Taipei`，CI 的 image 檢查會確認時區真的是 +0800。
- 未驗證：實機 CalDAV 查詢（需要帳密）。版號未調整，要發版時另外升。
## 2026-12-19 依使用者快取的 key 改成帳號＋密碼指紋
- 聯絡人、信件往來、部門群組、會議群組四個快取原本只用帳號當 key，改成與 `m2kcal.session_cookie` 一樣用帳號＋密碼指紋
  （`_user_key`）。密碼一換就重新向上游查。測試在 `test_m2k.py` 第 42 段。版號未調整。
## 2026-12-19 修正 review 找到的小 bug
- 缺開始時間（DTSTART）的事件不再讓整個列表失敗：略過並記一筆說明。
- 排程端點轉行事曆 UI：以 `parse_schedule` 算好的全天旗標為準，00:00 到隔天 00:00 的一般會議不再顯示成全天。
- `find_event_by_uid`：只有上游回 404 才說「找不到」（新的 `M2KNotFound`）且不重試；連線、權限錯誤照實說原因。
  `delete_event` 刪除後確認時讀取失敗，改說「已送出刪除，但確認時讀取失敗」並照樣附刪除前原文，不再誤報已刪除或丟掉備份。
- `retry_read`：`M2K_RETRY_TRIES=0` 時至少試一次（原本會 `raise None`）。
- 版號未調整。
## 2026-12-19 session 失效與查無帳號改用錯誤類別判斷
- 新增 `m2kcal.M2KSessionExpired`、`m2kcal.M2KNoAccount`（都是 `M2KError`）。要不要重換 session、位址是不是查無帳號，
  以前看訊息有沒有「過期」「查無此帳號」，改措辭就會壞（`_feeds_json` 的註解還特別警告別寫「過期」）；現在看類別。
- 丟這兩種錯的地方與以前訊息含那幾個字的地方一一對應，行為不變；訊息文字照舊給人看。測試在 `test_m2k.py` 第 44 段。版號未調整。

## 2026-12-19 重構：MCP server 依使用者的快取改成一個類別
- 聯絡人、信件往來、部門群組、會議群組四個快取改用 `_UserCache.get_or_load(auth, load)`：key 一律由類別用 `_user_key`
  （帳號＋密碼指紋）算，呼叫端不能自己挑 key；五處重複的「查快取、過期判斷、存回去」收成一個方法。行為不變。
  版號未調整。

## 2026-12-19 重構：從 m2kcal.py 拆出 m2k_guard、m2k_webmail
- 純搬移，52 個函式／常數搬家前後 AST 完全相同：`m2k_guard`（稽核日誌、憑證失效保護）、
  `m2k_webmail`（SSO 閘門 cookie、用帳密換 session、排程端點、公用行事曆）。`m2kcal` 重新匯出，`m2kcal.X` 照舊。
  `m2kcal.py` 剩下 CalDAV、通訊錄、IMAP、寫入與 CLI。
- 測試要換掉排程端點／公用行事曆的網路呼叫時，改換 `m2k_webmail._sched_get`、`m2k_webmail._feeds_get`
  （呼叫它們的 `fetch_schedule` 等已搬到 `m2k_webmail`）。換錯地方時 `tests/_offline.py` 會讓整支測試失敗。
- 重拿 sidecar 的 Dockerfile 一起 COPY 兩個新檔。版號未調整。

## 2026-12-19 重構：從 m2kcal.py 拆出 m2k_core、m2k_ics、m2k_render
- 純搬移，程式本身一行沒改（38 個函式／類別／常數搬家前後 AST 完全相同）：
  `m2k_core`（錯誤類別、台北時區、略過提示）、`m2k_ics`（時間解析、ICS 產生與解析、重複規則）、
  `m2k_render`（事件整理成文字、看板 HTML、UI JSON）。`m2kcal` 重新匯出這些名稱，`m2kcal.X` 的用法照舊。
- 重拿 sidecar 的 Dockerfile 一起 COPY 這三個檔；CI 的 sidecar image 檢查加上 `import m2kcal`（原本只 import 腳本，
  m2kcal 是在函式裡才載入，漏 COPY 也檢查不到）。版號未調整。

## 2026-12-19 CI 改在每個 PR 上跑
- 新增 `.github/workflows/ci.yml`：PR（含 dependabot）都會跑測試；`docker.yml` 發佈前呼叫同一份，PR 綠燈就是發佈前那套。
- 補上原本沒跑的：`tests/test_oauth.py`、ruff（只開 `ruff.toml` 列的規則）、行事曆 App 的 tsc 與重建後 `dist/` 一致性；
  PR 上另外 build 兩個 image（只 amd64、不推送）並檢查版號（會進 image 的檔案有改但版號沒動時提醒，版號已在 Docker Hub 或倒退時擋下）。
- 修正：`test_m2k.py` 的 find_free_slots「沒 Cookie」那段漏 stub 自動登入，每次跑測試都拿假帳密對公司 webmail 送登入請求。
  加 `tests/_offline.py`，離線測試連到非本機位址就整支失敗。
- 開發相依改裝 `requirements-dev.txt`（image 那份 `requirements.txt` 加 ruff）。

## 2026-12-19 重拿 sidecar 新增軟體通行金鑰（passkey）模式
- 版號 1.28.0。主服務程式沒變（`src/` 只有版號）；CI 會一併發佈 sidecar 新版。
- 起因：approval 的 `--dry-run` 在容器裡以 `no_number_shown` 失敗；在有 WebAuthn 的桌面瀏覽器看到，送出密碼後 Entra 會先出現
  「驗證身分識別」方式選單，數字要點了 Authenticator 通知才出現，而 approval 不會點（程式面確定；容器內尚未重現，也沒排除
  封存的密碼不對）。再加上帳號的密碼定期到期、每次換密碼都得重封，所以另做不依賴密碼的 passkey 模式。無密碼模式在該帳號實測
  走不通（登入頁只有通行金鑰與密碼）。
- `M2K_RENEW_MODE=passkey`：封存檔放 `{email, passkey}`，沒有密碼與 TOTP 金鑰。`scripts/register_gate_passkey.py` 在本機開
  Chromium、掛 CDP 虛擬 authenticator，使用者在安全性資訊頁新增通行金鑰後匯出（`WebAuthn.getCredentials`）並加密封存；sidecar
  登入時用 `WebAuthn.addCredential` 載入同一把金鑰，由它簽署 Entra 的挑戰，全程無人、不用手機核准。虛擬 authenticator 的設定放在
  `gate_cookie_lib.VIRTUAL_AUTHENTICATOR`，註冊與登入共用。
- 簽章計數每次登入前進，登入結束時封回封存檔（備份→讀回核對→對不上還原；寫不進去只記警告）。`passkey_not_accepted`（登入頁連續
  5 次輪詢仍要密碼）照一般失敗計次（我們從不填密碼，重試不會鎖帳號；不像 `wrong_password` 一次就暫停）。`_wait_passkey` 對換頁
  當下的暫時性例外容忍連續 8 次。整個「讀封存檔→登入→封回計數」用 `<封存檔>.lock`（flock）同一時間只讓一份在跑，拿不到鎖
  回 `secret/busy`（不計次）；封存檔寫入加 fsync；收尾階段的失敗都留一行 `stage=reseal` 警告，封回失敗時有 Telegram 就通知。
- passkey 模式不傳預告、不限時段、預設提早 24 小時；Telegram 選填。其他模式不受影響（不隱藏 WebAuthn 的邏輯只在 passkey 模式關掉）。
- 實機：本機無頭瀏覽器、以及用 `docker/renew/Dockerfile` 在本機建的映像（arm64、本機出口 IP）都用封存的金鑰登入成功
  （約 5～9 秒、沒有密碼與手機核准），簽章計數前進並封回，用封回後的檔案連續再登入也被接受（一次登入計數可能加不只 1）。
  **尚未驗證**：從 NAS 出口 IP／amd64 或 arm 硬體登入（Entra 風險偵測與較慢的機器，`passkey_not_accepted` 的 5 秒門檻）、
  長時間後的行為、`_wait_approval` 仍有同樣的暫時性例外問題（沒動）。
- 測試：section 39 擴充（假 CDP、假頁面、`attempt`／`main`／註冊腳本），對 18 個行為做 mutation 檢查全部轉紅。

## 2026-12-15 重拿 sidecar 新增數字核准與無密碼模式，並加上失敗保護
- 版號 1.27.0。主服務程式沒變（`src/` 只有版號）；CI 會一併發佈 sidecar 新版。
- `M2K_RENEW_MODE`：`totp`（預設，登入流程不變，失敗保護是新的，見下）、`approval`（封存檔只放帳號與密碼，不存 TOTP 金鑰；Entra 顯示數字時用
  Telegram 傳給使用者，使用者在手機輸入）、`passwordless`（帳號啟用手機登入時，連密碼都不存，帳號用 `M2K_RENEW_EMAIL`，
  不需要封存檔與 `M2K_RENEW_KEY`）。Telegram 只出站（Bot 發訊息），不接收指令；token 與例外內容不進日誌。
- approval／passwordless 的行為：登入前先傳預告（傳不出去就不登入，不算失敗）、約 60 秒後才開始；只在白天時段
  （`M2K_RENEW_ACTIVE_HOURS`，預設 09:00-21:00，時區看 `TZ`）；預設提早 48 小時開始；Entra 重送數字時再傳新的，
  不自己按「重送」或切換驗證方式；無密碼帳號若登入頁仍要求密碼 → `password_required`。
- 失敗保護（三種模式共通，**對 totp 是新行為**）：登入前先記成一次失敗、成功才歸零（途中崩潰或重啟也算數）；連續失敗 3 次暫停、
  次數存 `M2K_EXPIRY_FILE.fails`（原子寫入，重啟不歸零，寫不進去就不登入，內容壞掉視為暫停）；失敗後至少隔 12 小時；
  `wrong_password`／`password_required` 一次就暫停；還沒走到送出帳密的網路類失敗（login 階段 TimeoutError／Error）不計次、
  下個檢查週期再試；`--reset-failures` 解除、`--notify-test` 只驗 Telegram。起因：密碼被改掉後舊密碼會每個檢查週期重試，
  之前沒有上限。`m2k-auto-renew-ok` 日誌多了 `login_s=`。
- 登入畫面判斷更保守：已登入要求網址的 hostname 等於 host（Entra 網址的 redirect_uri 參數也含 host，不能用子字串）、
  只有確定是「保持登入？」畫面才按 `#idBtn_Back`、無密碼要連續兩次看到密碼欄才判 `password_required`；
  檢查間隔必須小於時段長度；`RuntimeError` 參數不是兩個短識別字串時只留例外型別。
- 容器內的瀏覽器不對頁面提供 WebAuthn：帳號登記通行金鑰後，Entra 會先顯示「臉部、指紋、PIN 或安全性金鑰」且不給密碼欄，
  容器沒有金鑰裝置會一直停在那頁（`/bridge/fido`），舊版因此找不到密碼欄；隱藏後回到密碼頁（容器實測）。無密碼模式在該帳號實測
  不可用（登入頁只有通行金鑰與密碼），會以 `password_required` 暫停。
- 半自動腳本 `renew_gate_cookie.py --browser orca`：預設把 `SMTP_USERNAME`（或 `--email`）填進登入頁並按下一步。
- `seal_renew_secret.py`：TOTP 金鑰可以留空（approval 用）。
- 測試：新增 section 39（假頁面跑完整等核准流程、用假的 `playwright.sync_api` 測 `login_once` 的分流、`main()` 的
  模式／時段／冷卻／暫停／預設值），對每個安全閥做 mutation 檢查。
- **尚未實機驗證**：`#passwordError` 選擇器（密碼錯誤偵測；抓不到時退回一般失敗計次，同樣最多 3 次）、無密碼登入頁
  實際畫面、Entra 核准時限（成功日誌的 `login_s=` 可用來判斷 `M2K_RENEW_APPROVAL_TIMEOUT_SECONDS` 夠不夠）。

## 2026-12-06 共用通行證的全自動重拿（密碼＋TOTP，sidecar）
- 版號 1.26.0。主服務程式沒變（`src/` 只有版號）；升版同時讓 CI 把 sidecar 發佈成 `a26007565/m2k-gate-renew:<版號>`（與主 image 同版號、同樣已存在就跳過，排在主 image 之後，失敗不擋主 image），NAS 直接 pull、不必自己 build。
- 採購的閘門軟體（oauth2-proxy／Entra SSO）不支援 offline_access 或其他可自動化的授權方式，是目前唯一能做到
  無人值守重拿的路；推翻下面 2026-12-06 稍早「不做」的結論，改為把密碼＋TOTP 金鑰都封存起來自動帶。
- 新增純函式模組：`scripts/totp.py`（RFC 6238，stdlib-only，驗過官方測試向量）、`scripts/secret_seal.py`
  （AES-GCM 封存，`AAD` 與主服務的 `TokenCrypto` 分開，金鑰也分開）、`scripts/atomic_file.py`（寫暫存→備份舊檔
  →原子換上，可還原）。`scripts/seal_renew_secret.py` 讓使用者在自己電腦上用 `getpass` 封存帳密＋TOTP 金鑰
  （顯示算出的驗證碼讓使用者對照 Authenticator App 確認沒打錯），輸出 `.enc`＋`.key` 分開存放。
- `scripts/auto_renew_gate_cookie.py`：headless 跑完整 SSO 登入（含 MFA 驗證碼輸入、跨 30 秒窗重試一次）、
  寫入前後都驗證閘門認不認（`/oauth2/auth` 回 202）才覆寫，失敗就還原舊檔；日誌只留分類後的失敗原因
  （`m2k-auto-renew-ok` / `m2k-auto-renew-fail stage=... reason=...`），絕不印密碼、TOTP 金鑰、驗證碼、Cookie。
- 獨立 sidecar image（`docker/renew/`），與對外服務的 m2k-calendar 主容器分開：只有這個容器拿得到解密金鑰，
  專屬 `/secret` volume 放密文，`/data` 與主容器共用（只寫入通行證本身）。本機 `docker build` 已驗證可建置
  （`python:3.12-slim` 需先裝 `libatomic1`，否則 playwright 內建的 node 執行不起來）；容器內以假密文路徑
  smoke test 過失敗路徑記錄正常、無洩漏。部署步驟見 `docs/deploy-nas.md`。
- 單元測試＋mutation test 全過（含 `main()` 的連續失敗計數器）。**已用真實帳密＋TOTP 金鑰實機驗證過**：
  使用者跑 `seal_renew_secret.py` 封存後，`--dry-run` 完整跑過一次 headless 登入＋MFA，6 秒內完成，
  驗證閘門回 202。過程中抓到三個只有實機才會現形的 bug 並修掉：
  (1) sidecar image 要設 `PLAYWRIGHT_BROWSERS_PATH=0`，不然 build 時用 root 裝的瀏覽器，執行時換成
  非 root 使用者找不到；(2) 輸入驗證碼畫面的送出鈕是 `#idSubmit_SAOTCC_Continue`（文字 Verify），
  跟登入／密碼畫面共用的 `#idSIButton9`是不同顆，點錯顆會卡到逾時；(3) 從『核准推播』切到『輸入驗證碼』
  有時候要點兩層（先跳出選單，再點『使用驗證碼』），原本只設計點一層——同時把 MFA 階段的例外統一標成
  `stage=mfa`，不要再讓逾時之類的例外逸出去被籠統標成 `stage=login` 誤導排查方向。
  還沒部署到 NAS（目前只在本機 docker 驗證過）。
- 重拿時機改成「快到期才換」（像憑證 renew）：登入成功時把通行證到期 epoch 記進 `M2K_EXPIRY_FILE`
  （sidecar 專屬 volume），之後每個檢查週期（預設 6 小時）只比對時間，進入到期前 `M2K_RENEW_MARGIN_HOURS`
  （預設 24）才登入；另外每次都打 `/oauth2/auth` 當保底（記錄不準或被提前撤銷時照樣會換）。沒有記錄（剛部署）
  就先登入一次建記錄；到期記錄寫不進去會在啟動時直接結束，免得每個週期都當成沒記錄而重複登入。
  網路不通（逾時／連線錯誤）一律不讓程式崩潰：有效性檢查查不到就當作還有效、不因此登入；登入後驗證遇到網路錯誤標 `reason=network`；寫入後重驗遇到網路錯誤改核對檔案內容。cookie 沒帶到期時間時用 7 天估計寫入記錄，否則每個檢查週期都會重新登入。
  `--dry-run` 不動到期記錄。測試含 mutation（拿掉 margin 判斷／保底／沒記錄分支／dry-run 隔離／啟動檢查各自會被抓到）。

## 2026-12-06（稍早）共用通行證的半自動重拿腳本
- 實測閘門不重發 Cookie（`/oauth2/*`、首頁、GraphQL、行事曆 API 都沒有 Set-Cookie），通行證 7 天到期後只能重新登入 SSO；
  SSO 要手機數字核准，所以做 `scripts/renew_gate_cookie.py`：拋棄式瀏覽器 profile、自動填帳號與印數字、先驗證再覆寫伺服器檔案、失敗還原。
- 當時不做「存密碼與 OTP 種子無人值守登入」：兩個因素放在同一處、風險遠大於現在只限 webmail 的通行證，也可能觸發風險偵測鎖帳號；
  要全自動應由 IT 提供專用服務帳號或在閘門開 offline_access／cookie refresh。（後續評估風險可接受後改做，見上）

## 2026-12-04（深夜）部署端共用閘門通行證（1.25.0）
- 一般使用者貼 Cookie 太難：管理者把整串 Cookie 存成 `/data/gate-cookie`（`M2K_GATE_COOKIE_FILE`），`m2kcal.shared_gate()` 只取
  `_oauth2_proxy*`（依 mtime／size 快取，檔案一改就生效）。**只共用通行證**，每人仍用自己的應用程式專用密碼換自己的 key，
  讀寫都是本人身分——不能共用「查找身份」，否則 book／update 會以該人身分建會議。
- 優先順序：自己貼的閘門 cookie ＞ 共用的；貼了沒有閘門 cookie 的舊式 Cookie 仍原樣用。有共用檔時 `M2K_REQUIRE_COOKIE` 不生效。
- 共用通行證失效（帶了閘門 cookie 仍被導去 SSO）→ 由 `login_cookie` 產生訊息「請通知管理者更新」並留日誌 `m2k-shared-gate-rejected`；
  session 過期後重換的呼叫點（他人行程、公用行事曆、寫入）用 `_cookie_refresh` 把這個原因原樣丟出，不退回「請重貼 Cookie」。
  自己貼的失效維持原說法，有共用檔時多提示「重新連接時 Cookie 欄留空即可改用共用通行證」。
  沒有共用檔時這也讓重換失敗的訊息變準：改顯示真正原因（例如密碼不對、被導去 SSO），不再一律叫人重貼 Cookie。
- 共用通行證只給 OAuth 登入與 stdio（`_may_use_shared_gate`）；HTTP Basic 不套用，免得陌生人借管理者 SSO session 試密碼。
- 共用閘門下登入「沒拿到 key」不計入憑證失效（可能是 session 綁閘門身分，計了會連 CalDAV 一起擋），負快取拉長到 15 分鐘。
- 檔案簽章含 inode／ctime（原子替換同大小也重讀）、吃 BOM、讀不了留 `m2k-shared-gate-unreadable`。
- 實測注意：對 mail 伺服器用 curl 預設 UA 一律 410（機器人過濾），要帶瀏覽器 UA 才看得到閘門的 302；
  帶瀏覽器 UA 時登入入口、排程端點、寫入用的 calsrv API 全部被同一道閘門擋。
- 未驗證：Mail2000 登入是否綁閘門身分（A 的通行證＋B 的應用程式專用密碼）——先前實測是同一人；需第二位使用者實測。
  共用通行證在伺服器端實際壽命（瀏覽器端標 7 天）。

## 2026-12-04（晚）閘門 cookie 貼一次、key 自動續；登入頁 Cookie 欄位可設為必填（1.24.0）
- 真實登入（Entra 免密碼＋數字核准）後實測：閘門只多兩個 cookie `_oauth2_proxy_0／_1`（瀏覽器端效期 7 天，
  伺服器端實際撐多久**尚未量測**）；Mail2000 另有一層 SAML 才發 `key`（session cookie）。
  **只帶 `_oauth2_proxy_*`、用應用程式專用密碼 POST `/cgi-bin/login` 換得到 `key`，排程端點 rspCode=0。**
- 做法：`m2kcal.gate_cookie` 只取 `_oauth2_proxy*`；`login_cookie(auth, gate)` 把它跟著登入請求送出，回傳
  `<gate>; key=…`；`session_cookie` 快取與失敗負快取連閘門指紋一起算；`m2k_mcp_server._cookie` 有閘門 cookie
  就自動換 key（過期重換），沒有才原樣用貼的 Cookie；book／update_event／find_group 的健檢同樣帶閘門。
- 登入頁：環境變數 `M2K_REQUIRE_COOKIE=1` 時 Cookie 欄位必填、沒有 `_oauth2_proxy_*` 當場退回；有貼就用日後
  同一條路驗證（自動換 key 再查自己），token 只封閘門 cookie（約 5.5 KB，token 約 7.6 KB；實測部署用的
  反向代理收 8.3 KB 的 Authorization 標頭仍放行）。預設仍是選填。
- 自動換 key 失敗時（或 HTTP 只帶 X-M2K-Cookie、沒有 Basic 拿不到帳密），若貼的整串裡還有 `key`，退回原樣使用——與舊做法一致；OAuth token 只封閘門部分，沒有 key 可退。
- webmail 登入也計入憑證失效保護（`via=weblogin`，與 CalDAV 共用計數）：有閘門 cookie 後錯的密碼才送得到 Mail2000，撤銷的密碼不能每 2 分鐘送一次。只計「200 沒拿到 key」；被閘門導走（3xx）、401／403、連線錯誤都不計（只放掉試探名額）。OAuth `/login` 驗證不計（`track=False`）。
- `gate_cookie` 只收合法 cookie 值（ASCII、無空白／引號／分號）：貼上夾到全形分號時整段丟掉，不再等送出時才丟 UnicodeEncodeError。
- 未驗證：閘門 session 伺服器端壽命；從 NAS 出口 IP 用同一組閘門 cookie 是否通過（只在開發機測過）。

## 2026-12-04 修正紀錄：自動換 session 失敗要說真正原因；缺 Date 的信不再誤報
- 實測（從開發機）`mail.gss.com.tw` 的 `/`、`/cgi-bin/login`、排程端點全部 302 → `/oauth2/start`，
  連帶假帳密、假 `key` cookie 也一樣——**1.15.0 的「帳密自動換 session」在該環境已失效**，
  下面 2026-09-22 那段的實測結論過時。部署主機（NAS）看到的是否相同**尚未驗證**。
- 使用者回報「頁面還抓得到」：已登入瀏覽器的 cookie 名稱除 `key` 外還有 `_oauth2_proxy_0`／`_oauth2_proxy_1`
  （oauth2-proxy 的分段 session cookie）。使用者腳本是頁面內 `fetch(..., {credentials:"include"})`，
  整個 cookie jar 自動帶上，所以不受影響；MCP 只送 `key`，過不了閘門。程式本來就把貼上的 Cookie 原樣送出，
  所以修在**提示與錯誤說明**：教使用者複製整串 Cookie（Network → Request Headers），3xx 明講是 SSO 閘門。
  **尚未用真 cookie 實測整串貼上能通過**（使用者貼的值未被使用）；`_oauth2_proxy` 的壽命也未知。
- 團隊回報疑似「架站服務的來源 IP 被鎖」。佐證／反證：同一次呼叫裡伺服器的 IMAP 與 CalDAV
  （`/cgi-bin/cal/caldav/`，與排程端點同主機同前綴）都成功，只有 webmail 登入與排程端點失敗，
  所以不像整台被封，較像特定路徑被擋或只對白名單 IP 放行。**未驗證**；判別法：在 NAS 上對
  `/cgi-bin/login`、CalDAV、排程端點各打一次不帶憑證的請求，比對狀態碼（判讀表見下方）。
  `login_cookie`／`_gate_rejected` 因此新增 401/403 →「來源 IP／存取規則被擋」的說明，並在其餘失敗訊息帶 HTTP 狀態，
  不再把 IP 被擋誤報成「帳密可能不對」。
- `login_cookie` 區分「被導向 SSO」與「密碼不對」；`agenda`（未分享路徑）、`others_agenda`、
  公用行事曆、寫入共用 `_no_session_detail()`，帶出自動換失敗的原因＋手動提供 Cookie 的做法，
  不再回「請確認帳密設定」。
- `imap_recent_contacts`：信件缺 Date 只少了 `last`，不再記成「聯絡人池可能不完整」。
- 已知：寫入（`_calsrv`）同樣依賴這組 session，閘門若在部署端也存在，book/update/delete 會一併失敗。

- **NAS 上的判別步驟與判讀表**（**尚未取得 NAS 的實測結果**；開發機的結果是三個都 302 → `/oauth2/start`）。
  在 NAS 上不帶任何憑證各打一次：

  ```
  curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' https://mail.gss.com.tw/cgi-bin/login
  curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' -X PROPFIND https://mail.gss.com.tw/cgi-bin/cal/caldav/
  curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' 'https://mail.gss.com.tw/cgi-bin/cal/calsrv/schedule/x@example.com/instances?starttime=1&endtime=2'
  ```

  | NAS 的結果 | 代表什麼 |
  |---|---|
  | 三個都 302 → `/oauth2/start`（同開發機） | NAS 也在 SSO 閘門後面、來源 IP 沒被鎖。webmail 路徑只能手貼整串 Cookie，「帳密自動換 session」在這個環境無解 |
  | login、排程端點正常（200／回登入頁），CalDAV 回 401 | NAS 不經閘門（來源 IP 在白名單）。自動換 session 理論上行得通，失敗該另查（密碼被撤銷等） |
  | 任一路徑回 403，或逾時、連線被重設 | 較像來源 IP 被伺服器層擋；若 CalDAV 也一樣才是整台被封，只有 webmail 路徑才是特定路徑被擋 |
  | login 被擋（302／403）但 CalDAV 回 401 | 閘門或規則只涵蓋 webmail 路徑，與原始回報一致（同次呼叫 IMAP、CalDAV 成功，只有 webmail 登入與排程端點失敗） |

  單一結果不能證明「IP 被某人的失效密碼觸發封鎖」——那還需要 mail 伺服器端的封鎖與驗證失敗紀錄。

- 診斷與保護（回應「log 一堆 401，看不出誰失效」）：
  - 日誌裡 `127.0.0.1` 的 `GET /mcp 401` 是容器健康檢查（每 30 秒、不帶 token），正常；真正的是
    `172.18.0.1`（docker 閘道＝反向代理轉進來）的 `POST /mcp 401`，原本日誌看不出原因與帳號。
  - 新增 `m2k-mcp-401`（原因、過期 token 的帳號、真實 IP）、`m2k-upstream-auth-fail`（哪個帳號被上游 401）、
    `m2k-upstream-auth-blocked` 稽核行（stdout，不寫 auth.log）；解讀見 docs/deploy-nas.md。
  - **保護**：同一組憑證連續被上游 401 兩次 → 暫停送出 15 分鐘（擋在 `_offload`／日曆 UI 入口，不經 `/login`）。
    只算 401：caldav 對 401／403 都丟 `AuthorizationError`，所以看 `e.status`，403 不算。
    實測（本機一律回 401 的假伺服器、**依序**連叫）：同一失效憑證連叫 6 次 `agenda`，帶憑證請求 6 → 2；
    `others_agenda` 連叫 6 次的 webmail 登入 POST 6 → 1（登入失敗快取 120 秒）。
    **限制**：工具並行，偵測到失效前同時進來的呼叫會一起送出；會記失敗、被擋的是 CalDAV、IMAP、CardDAV
    （`others_agenda`／`find_room_slots` 不經這三者，只受登入失敗快取約束）；`/login` 驗證不計入
    （`connect(track=False)`，它有自己的節流與 `auth.log`），所以 `m2k-upstream-auth-fail` 指的是某個 token 帶著失效密碼。
  - 修補後的細節：登入失敗快取與 session 快取改以（帳號, 密碼指紋）為 key，別人用亂猜的密碼不能毒化或借走
    本人的快取，連線錯誤（密碼沒送出）不快取；到期試探沒有結論（逾時、403）時放掉，不多擋一個週期；
    `find_group` 通訊錄被 401 後立刻回錯誤，不逐一送子部門、不退回 CalDAV；日誌欄位（帳號、IP）寫入前過濾
    空白、換行、`=`；401 日誌的健康檢查豁免也認 `::ffff:127.0.0.1`；`imap_recent_contacts` 的 Date 標頭含
    8-bit 字元時 email 套件回 Header 物件，原寫法會讓整批聯絡人消失，已一併處理（兩層防線，都有測試）。
  - 獨立審查後再補：IMAP 先看 RFC 5530 回應碼，沒有碼時寧可多算（只排除 abort、BAD、狀態錯誤、暫時性字眼），不靠 Mail2000 未知的措辭；
    **殘留風險**：沒有回應碼又不像暫時性的 NO（如帳號沒開 IMAP）會被誤算成密碼失效並擋該使用者 15 分鐘，
    靠 `m2k-upstream-auth-fail … via=imap detail=…` 事後確認；CardDAV 的 401 沒轉址就算、有轉址才比（解碼後的）路徑；
    webmail 登入送出後被對方切斷（ConnectionError 包 ProtocolError）照常快取；`book`／`update_event`
    的與會者健檢遇到通訊錄 401 往上丟，不再繼續往 webmail、CalDAV 各送一次；`M2KAuthRejected` 訊息自帶恢復方式；
    webmail 登入只有「連不上」才不快取，讀取逾時（密碼已送出）照常快取。
  - **已知、未處理**：(1) 密碼正確但排程端點一直回 302 時，`others_agenda` 每次呼叫重登一次、`_calendar_payload` 每個未分享的人各重登一次；
    (2) 只走 webmail 登入的路徑（`others_agenda` 等）送失效密碼最多每 120 秒一次，且不觸發保護；
    (3) `tests/test_oauth.py` 不在 CI（`.github/workflows/docker.yml` 只跑 `test_m2k.py`），`/login` 與 401 日誌的測試只在本機跑。
  - 訊息措辭：被導向 `/oauth2/` 才說 SSO 閘門，其他轉址老實說原因不明；閘門／403 訊息保留「過期」二字，
    讓自動換來的 session 失效時，讀取路徑照舊重新登入一次（失敗有 120 秒負快取，不會一直送密碼）。
  - 仍是假說、未驗證：NAS 被 Mail2000 鎖 IP 是否由某人失效的密碼引起。判別仍需 mail 伺服器的封鎖／驗證失敗紀錄
    （含失敗帳號）。**這個修正本身不會解除目前的封鎖或 SSO 閘門。**

## 2026-09-22 修正紀錄：自動換 webmail session，查同事行程免貼 Cookie，發 1.15.0
- 實測 CalDAV 那組帳號＋應用程式專用密碼純 POST `/cgi-bin/login`（免 challenge）即換到 `key` session，
  打排程端點正常。MCP 改為：沒有明確 Cookie 時用該請求的帳密自動換、記憶體快取 10 分鐘、過期自動重換。
  `others_agenda`、`find_free_slots` 帶 attendees 因此免設定即可用；手動 Cookie 保留為覆蓋。ADR 0002→0003。
- 清掉舊的 `M2K_M`/`M2K_SSNID` 短效 token 設定（m2kgroup 只靠 Cookie 即可）。
- `rspCode -102` 有 rspMsg 時照實顯示（區分查無帳號與請求無效）。
- 查證新版 GraphQL `/8/api/graphql` 無行事曆能力（見 docs/m2k-graphql-findings.md），維持 REST。

## 2026-09-21 修正紀錄（傍晚）：找回 8/19–8/20 遺失的 10 個 commit，發 1.14.0
- 8/25 的 `git filter-branch` 改寫讓 main 少了 8/19–8/20 的 1.7.0～1.13.0（`find_group`、
  `agenda`/`list_events` 帶 `person` 查已分享行事曆、行事曆 UI 多人疊加、`find_free_slots`
  讀已分享行事曆算共同空檔、image 安全強化、鎖 `mcp<2`）。Docker Hub 上那些 tag 一直存在，
  而 NAS 一直跑 1.13.0；今天早上發的 1.6.4 曾把 `latest` 蓋成缺這些功能的版本。
- 已把那 10 個 commit 的合併 patch 套回 main（三方合併、解衝突），與今天的排程端點/
  Cookie 透傳並存：`find_free_slots` 帶 attendees 有 Cookie 查任何人、沒 Cookie 退到已分享
  行事曆；`freebusy_others`（schedule-outbox，此站台 404）不再保留。caldav 維持延遲載入。
- 版號跳到 1.14.0（Hub 上 1.7.x～1.13.0 已被占用）。之後 bump 前先看 Docker Hub 既有 tag。

## 2026-09-21 修正紀錄（下午）
- MCP 新增 `others_agenda`，`find_free_slots` 帶 attendees 改走排程端點：webmail Cookie 透傳
  （stdio `M2K_COOKIE`、HTTP `X-M2K-Cookie`、OAuth 登入頁選填欄位加密封進 token），伺服器不存。
  OAuth 登入時有貼 Cookie 會順手驗一次，壞的當場退回。ADR 0001 改為 superseded by 0002。

## 2026-09-21 修正紀錄
- 兩支使用者腳本合併成一支 `userscripts/m2k-calendar.user.js`：排會議面板與多人看板
  改成同一面板的兩個頁籤，單一入口、共用搜人與通訊錄邏輯。
- 改用**排程端點**看任何同事的完整行事曆（不必對方分享），排會議面板新增
  「查看與會者空檔」：一人一列的週時間軸 + 共同空檔列，點一下回填日期時間。
- 修掉看板的時間偏移 bug：排程端點的 `dtstart`/`dtend` 已是 epoch 秒，
  原本又加了一次 offset（且 offset 有時是字串 `"28800"`）。
- CLI/MCP 的 `find_free_slots` 帶 attendees 時改成明講此站台不支援，
  引導到 webmail 使用者腳本；連同無用的 `freebusy_others()` 一併刪除。
- 新增 `CONTEXT.md`（領域語彙）與 `docs/adr/0001-others-calendar-only-in-userscript.md`
  （他人行事曆只在使用者腳本實作的決策紀錄）。

## 2026-07-07 修正紀錄
- `m2kcal.py` 可預期錯誤改丟 `M2KError`（原 `sys.exit` 會殺掉 MCP server）；CLI 於 `main()` 統一接住。
- 抽出 `put_and_verify()`，CLI 與 MCP 的 book 共用 PUT+GET 驗證邏輯；移除 `cmd_book` 重複輸出與死碼（`fmt_event`、未用 import）。
- `m2kgroup.py` 分頁參數修正為已實測的 `pageno`、端點改 `adb2main_mds`（原 `page` 參數會靜默截斷成 25 人）。
- `m2k-group-book.user.js` 補 HTML 跳脫（通訊錄姓名/部門塞 innerHTML 前 escape），v0.4.1。
- 測試補 `parse_ics`/`_linkify`/`_rrule_text`/`M2KError`，共 30 項。
- 目錄結構調整：`src/`、`tests/`、`userscripts/`、`docs/`；`README-使用說明.md` 改名 `README.md`；移除已完成任務的 `commit.sh`。
- 新增 OAuth bridge（`--oauth`，`src/m2k_oauth.py`）：OAuth 2.1（DCR+PKCE）＋ /login 驗證
  CalDAV ＋ 無狀態 AES-GCM 加密 token（伺服器不存憑證），供 claude.ai Connectors（手機/網頁）
  使用。已實測：metadata/註冊/authorize 轉導/登入頁/假憑證拒絕/無 token 401/Bearer 全鏈路。
  另確認 `mail.gss.com.tw` 為公網可達（219.87.91.68），部署只需公網 HTTPS 主機。
- 安全 review（Gemini）後補強：/login 同交易連錯 5 次作廢（防暴力猜測）、登入頁安全標頭
  （X-Frame-Options/CSP/no-store）。「open redirect」為誤報——mcp SDK 已對註冊 redirect_uri
  完全比對。已知取捨：伺服器金鑰若外洩，未過期 token 內的憑證會曝光 → 金鑰檔 0600、
  可換金鑰全面撤銷、單人撤銷走撤 app password。
- 新增 Dockerfile / requirements.txt / .dockerignore 供 HTTP/OAuth 公用部署
  （本機網路連不上 Docker Hub，build 待部署主機驗證）。
- 本機 Claude Code 已註冊 stdio MCP（user scope，`claude mcp list` 顯示 Connected）。

## 專案目標
把難用的公司 m2k 信箱行事曆（Openfind Mail2000）變好用：CLI 查詢/建立會議、
webmail 使用者腳本做群組排會議與多人看板。

## 技術發現摘要（都已實測）
- **m2k = Openfind Mail2000**，主機 `mail.gss.com.tw`,傳統 cgi-bin 架構。
- **登入是 SAML SSO**（`/cgi-bin/saml_login`）→ 獨立程式無法用帳密自動登入。
- **CalDAV（SabreDAV）**:`https://mail.gss.com.tw/cgi-bin/cal/caldav/`,HTTP Basic + **應用程式專用密碼**。
  - 讀（PROPFIND/REPORT）✓;寫（PUT）會回 500「system error」**但其實有建立成功**（存檔後的通知步驟報錯）→ CLI 已改為 PUT 後 GET 驗證。
  - ICS 需 **TZID=Asia/Taipei + VTIMEZONE + 本地時間**，純 UTC/浮動時間會被拒。
  - CalDAV 家目錄**只含自己的日曆**（他人日曆不在其中）。
- **通訊錄（adb2）**:同源、只靠 cookie。
  - 群組/部門展開：`/cgi-bin/adb2main_mds`(`command=list`,分頁參數 `pageno`)。
  - 部門樹：**不在** `adb2tree_mds`（那支只回幾個頂層目錄）。子部門與成員都在 `adb2main_mds` 列表的 `input[name=Entries]`:`adbetype="D"` 子部門、`adbetype="C"` 人（`email` 屬性）。
  - 人員搜尋：`/cgi-bin/adb2search_mds`(`command=mdssearch`)。
  - **純郵件群組（distribution list）無法展開**——成員在郵件伺服器端，通訊錄查不到。
- **行事曆 feeds API（看多人/他人）**:`/cgi-bin/cal/calsrv/feeds/default/{default|subscribed/N|public/<id>}/events/instances/?starttime=&endtime=`(epoch 秒)。
  - 回傳 `{instances:[{summary,dtstart,dtend,organizer,attendee,...}]}`;同源、沿用登入。
  - 清單：`/cgi-bin/cal/calsrv/feeds/default/{type}/` → `{calendars:[{id,display_name,feeds,color,...}]}`。
- **分享是「擁有者授權制」**:你能看他人日曆，是對方/管理者發佈授權給你（自動進 subscribed）;**觀看端無法自行訂閱**。但排程端點（見下）不受此限，可用 email 直接查任何同事的完整行程。
- **排程端點（看任何同事）**:`/cgi-bin/cal/calsrv/schedule/{email}/instances?starttime=&endtime=`(epoch 秒)，對全公司開放、**不必對方分享**，回完整事件（`summary`/`organizer`/`attendee`，`attendee` 含 `attendee_reply_status`:0 未回覆、1 已接受、2 已拒絕、3 暫定）。
  - 只吃 **webmail cookie**（Basic 認證直打會被 nginx 回 410）→ 只能在瀏覽器內用。
  - `dtstart`/`dtend` 直接是 **epoch 秒**，不可再加 offset（`offset` 有時是字串 `"28800"`，加了會整批偏移）。
  - 實測（2026-09-21，對未分享同事）：查詢窗用**區間重疊**比對，起點落在事件中間仍回傳，跨日請假不會漏、窗不必前推。
    不存在的帳號回 HTTP 200、`rspCode=-102`、無 instances；cookie 壞掉/過期回 `rspCode=-100 Invalid Session`（仍 HTTP 200）。
    瀏覽器外透傳實測可用，且 13 個 cookie 裡**只有 `key` 是必要的**。feeds 清單裡**沒有 email**，自己的 email 只能問使用者。
    `attendee_reply_status` 2/3 的對應仍是從樣本推的，探測期間沒有 2/3 的事件可核對。
- **加與會者、通知**:CalDAV 無排程（`schedule-outbox` 404）→ 與會者只記錄、不自動通知。要通知走 webmail 原生「會議排程」流程（有「寄送通知信」）。

## 交付物（檔案）
| 檔案 | 用途 | 狀態 |
|---|---|---|
| `src/m2kcal.py` | 行事曆 CLI（CalDAV）:cals/agenda/list/**board**/book/raw/diag | ✅ 真實環境驗證（讀+寫+看板） |
| `src/m2kgroup.py` | 通訊錄群組展開 CLI（需帶 session token） | ✅ 語法+離線測試（實務被腳本取代） |
| `userscripts/m2k-calendar.user.js` | webmail 使用者腳本：排會議（搜人/搜部門遞迴/貼 email、查與會者空檔與共同空檔、一鍵建立）＋ 多人看板（可用 email 加人、不必對方分享） | ✅ 離線測試 + 實機探測 |
| `src/m2k_mcp_server.py` | MCP server：讓 Claude 直接查行程/建立會議（CalDAV） | ✅ 語法驗證（需 `pip install "mcp[cli]~=2.3.0"`） |
| `skill/SKILL.md` | m2k-calendar skill（供 Settings ▸ Capabilities 匯入） | ✅ |
| `tests/test_m2k.py` | 離線單元測試 | ✅ 30 項全過 |
| `README.md` | 使用說明 | — |
| `docs/m2k-calendar-cli-feasibility.md` | 完整技術分析報告 | — |
| `.env.example` | 環境變數範本（複製成 `.env`） | — |

## 測試狀態
- 離線單元測試 `python3 tests/test_m2k.py` → 30 項全過（ICS 產生/解析/TZID/時間解析/linkify/rrule/通訊錄解析）。
- 真實環境：`cals`✓、`agenda` 讀取✓、`book` 建立（GET 驗證）✓、autocomplete 資料✓、feeds 讀他人事件✓、看板渲染✓。
- 通訊錄遞迴（`tests/live_adb2_probe.js`，實機 10 項斷言全過）:遞迴人數遠多於本層、請求數=部門數、超界頁會回捲、email 全小寫。
- CLI `board` 用你真實資料開瀏覽器：功能已具備，建議再自行開一次確認畫面。

## 已知限制
1. **book 會回 500 但實際成功** → 已用 GET 驗證繞過（非 bug，是 Mail2000 後端通知步驟）。
2. **純郵件群組展不開**——資料源不開放，無解。
3. **看他人完整行事曆不必對方分享**（走排程端點），但端點只吃 webmail cookie。使用者腳本天生
   有 cookie；MCP 要使用者從瀏覽器複製 Cookie 提供（stdio `M2K_COOKIE` / HTTP `X-M2K-Cookie` /
   OAuth 登入頁貼上），伺服器不存、短效過期需重貼。決策見 `docs/adr/0002-mcp-cookie-passthrough.md`。
4. **多層部門**已遞迴展開（本部門 + 所有子孫部門，跨部門去重）;每個部門一支請求，節點上限 300。搜部門時頂層沒中才搜整棵樹（部門多時要幾十秒，跑完快取）。
5. **GIL 警告**:Python 3.13t + lxml 的環境警告，加 `PYTHON_GIL=0` 可消，無害。
6. **靜默吞錯已改為留痕**:解析失敗仍會跳過該筆（比整批失敗好），但會透過
   `m2kcal.note()` 累積，由 MCP tool 回覆末尾的「⚠ 有資料被跳過」列出。
   警告用 thread-local 隔離，不會混到別的使用者。

## 待辦（TODO）
- [x] 決定並實作跨使用者查詢：改走**排程端點**查任何同事的完整行事曆（不必對方分享），
      在使用者腳本內算忙碌時段與共同空檔；不再走 CalDAV free/busy。
- [ ] 「一鍵發佈我的行事曆」給某人/群組（用 `pubCal*` 端點，分享方向）。
- [x] 把兩支使用者腳本（群組排會議 + 多人看板）**合併成一支**、單一入口。
- [ ] 群組 book 通知：展開成員後**逐一寄 .ics 邀請信**（或走原生排程流程）。
- [ ] CLI 加 `delete` 指令清理測試/舊事件。
- [x] 多層部門**遞迴展開**子部門成員（會多打幾支請求）。
- [x] 把 CalDAV 查詢/book 包成 **MCP**(`m2k_mcp_server.py`)。
- [x] 產出 **Skill**(`skill/SKILL.md`)。
- [ ] （選）腳本內靜音 GIL 警告，免每次加 `PYTHON_GIL=0`。
- [x] MCP 查他人行事曆：`others_agenda` + `find_free_slots` 帶 attendees，cookie 透傳、
      **只在 client 端/token 內持有、伺服器不儲存**（登入是 SAML，無法用帳密換 cookie）。
- [ ] 新版 webmail 有 `/8/api/graphql`（信件 API）；行事曆/排程是否也有 GraphQL 版本未查，
      若有可能一次查多人。用 DevTools 開排程頁抓請求即可評估。
- [x] MCP 公用化：`--http` 啟動 streamable-http，認證採「每請求帶各自的應用程式專用密碼
      （Basic over HTTPS，pass-through 到 CalDAV）」，伺服器不保存憑證；stdio 模式並存。
      已實測：stdio 與 HTTP 兩模式工具呼叫、無/壞 Authorization 拒絕、假憑證轉拋 CalDAV 401。

## 打包方式
可以直接打包。deliverable 為 `src/`、`tests/`、`userscripts/`、`docs/`、`skill/`
與根目錄的 `README.md`、`PROGRESS.md`、`.env.example`。

**打包前請排除（機密/暫存）**：`.env`(密碼！)、`m2k-board.html`、`m2k-board-sample.html`、
`.env.test`、`__pycache__/`。（`.gitignore` 已涵蓋這些。）

建議用 `git archive` 打包（自動套用 .gitignore 範圍外的追蹤檔案）。
