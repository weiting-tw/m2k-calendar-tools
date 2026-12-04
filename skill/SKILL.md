---
name: m2k-calendar
description: >
  查詢與操作公司 m2k（Openfind Mail2000）行事曆。當使用者要看自己的行程、
  未來幾天的會議、查某段期間的行程、建立/預約會議、產生行事曆看板、
  用通訊錄展開部門成員排會議、或想看他人/多人/公用行事曆時使用。
  關鍵字：m2k、Mail2000、行事曆、行程、會議、排程、預約、agenda、book、
  看板、CalDAV、部門、與會者、開會。
---

# m2k 行事曆 skill

m2k（Mail2000）行事曆工具組。**先依情境選工具**：

| 使用者想做 | 用什麼 |
|---|---|
| 查自己行程 / 建會議 / 改會議 / 刪會議（Claude 直接做） | MCP 工具：`agenda` / `list_events` / `book` / `update_event` / `delete_event` / `list_calendars` |
| 查同事的行事曆（「某人這週有什麼會」） | `agenda` / `list_events` / `show_calendar` 帶 `person`（模糊名字或完整 email；有分享讀完整內容，沒分享自動改用排程資料，只有時間、標題與出席狀態） |
| 關鍵字搜會議（標題/地點/描述） | MCP 工具：`search_events` |
| 找空檔（「明天哪裡有空 1 小時」「找我跟 A、B 都有空的時間」） | MCP 工具：`find_free_slots`（帶 `attendees` 會自動換 webmail session 查所有人） |
| 查會議室空檔（「明天下午哪間 3F 會議室有空」） | MCP 工具：`find_room_slots`（`rooms` 給名稱關鍵字，名稱含該字的各自列空檔；省略則列出所有公用行事曆。會議室不是帳號，`find_free_slots`／`others_agenda` 查不到） |
| 看同事的行程（「pekka 下週有什麼會」） | MCP 工具：`others_agenda`（自動換 webmail session，任何人都查得到） |
| 模糊人名查 email（「把 pekka 加進會議」） | MCP 工具：`find_person`（行事曆歷史＋信件往來；設 M2K_DIRECTORY_FILE 通訊錄匯出檔可涵蓋全公司） |
| 模糊群組名展開成員排會議（「約某某部門開會」） | MCP 工具：`find_group`（優先讀公司通訊錄的**正式部門群組**——CardDAV，用應用程式專用密碼即可；查無部門才退回你參與過的定期會議。多候選/名單要向使用者確認後再 book） |
| 建重複會議 / 加提醒 | `book` 的 `repeat`（daily/weekly/monthly）+ `repeat_until`、`reminder_minutes` |
| 互動行事曆畫面（週/月檢視、UI 上直接增改刪、拖曳改時間） | MCP 工具：`show_calendar`（支援 MCP Apps 的客戶端會渲染 UI；只有它會帶出畫面，多人用 `person` 逗號分隔疊在同一個畫面） |
| 回覆會議邀請（接受/暫定/拒絕，只改自己日曆） | MCP 工具：`respond_event` |
| 查自己行程 / 建會議（終端機） | `python3 src/m2kcal.py ...` |
| 產生看板 HTML（每天一欄） | `python3 src/m2kcal.py board --days 7` |
| 展開部門成員、群組排會議＋寄通知信、查與會者空檔、多人/他人行事曆合併看板 | webmail 腳本 `userscripts/m2k-calendar.user.js` |

## 認證（CLI / MCP 共用）

- 走 CalDAV + **應用程式專用密碼**（公司是 SAML SSO，一般密碼不能用；到 webmail 設定產生）。
- 憑證放環境變數或專案根目錄 `.env`：`M2K_URL`（已內建預設）、`M2K_USER`、`M2K_PASS`。
- webmail 使用者腳本不需憑證，同源沿用瀏覽器登入。

## CLI 快速參考（src/m2kcal.py）

- 列日曆：`python3 src/m2kcal.py cals`
- 未來 N 天（依天分組）：`python3 src/m2kcal.py agenda --days 7`
- 指定期間：`python3 src/m2kcal.py list --start 2026-07-01 --end 2026-07-31`
- 建立會議：`python3 src/m2kcal.py book --title "週會" --start "2026-07-10 14:00" --end "2026-07-10 15:00" [--location ...] [--attendee a@example.com]`
- 看板 HTML：`python3 src/m2kcal.py board --days 7`
- 除錯：`raw`（印現有事件原始 ICS）、`diag`（權限/端點診斷）

## MCP server（src/m2k_mcp_server.py）

提供工具 `list_calendars` / `agenda` / `list_events` / `book` / `update_event`
（修改既有會議：標題/時間/地點/描述/增減與會者，uid 取自查詢輸出的 `id:` 欄位）；
設定範例見 README「四、MCP server」。
建立/修改/刪除寫在自己的日曆（有與會者時伺服器會同步到與會者的行事曆並寄信）；查詢除自己外，也能看同事「已分享給你」的
日曆（`agenda`/`list_events` 帶 `person`，走 CalDAV，未分享則讀不到）。
三種模式：stdio（本機、環境變數憑證，預設）、`--http`（公用部署，每請求帶
`Authorization: Basic`）、`--oauth`（claude.ai Connectors／手機 app，OAuth 2.1 +
無狀態加密 token）。後兩者伺服器都不保存帳密。

## 行為須知（避免誤判結果）

- book / update_event 寫入後會自動讀回驗證，以驗證結果為準。
- 時間輸入格式 `YYYY-MM-DD HH:MM` 或 `YYYY-MM-DD`（台北時間）；ICS 內部用 TZID=Asia/Taipei + VTIMEZONE。
- CLI（`m2kcal.py book`）走 CalDAV：`--attendee` 只寫入自己的事件、**不會寄邀請，對方行事曆也不會出現**。
- MCP 的 `book` / `update_event` / `delete_event` 走 webmail 原生 API：**有與會者時，一寫入伺服器就會
  寄邀請／更新／取消通知，並同步到與會者的行事曆**。這是對外動作——時段、名單、內容先讓使用者
  確認再呼叫。沒有與會者就只動自己的行事曆；別人召集的會議只改／刪自己那份、不通知任何人。
- 會議連結（`url`）寫在描述第一行「會議連結: …」，不要把同一個網址再塞進 description。
- 可預期錯誤（帳密錯、時間格式錯、找不到日曆）會回「錯誤：...」訊息，MCP server 不會因此中斷。
- 重複會議（RRULE）：`update_event` / `delete_event` 預設動**整個系列**；`occurrence` 只改／只取消那一次，
  `update_event` 的 `from_occurrence` 改那一次及以後。拆分後會回新 id，後續修改用新 id。
- 使用者給模糊人名時，先用 `find_person` 查 email；**多個候選或查無時必須向使用者確認，
  絕不自行猜測 email**。資料源是行事曆歷史，沒開過會的人查不到（公司通訊錄需 webmail session）。
- book/update 改時間會附「⚠ 與現有行程重疊」警告；剛建立幾秒內的事件可能因伺服器索引延遲漏報。

## 已知限制

- 純郵件群組（distribution list，如 xxx@example.com）無法展開成員（資料源不開放）。
- 看同事行程（`others_agenda`、`find_free_slots` 帶 attendees）走 webmail 排程端點，需要使用者提供 webmail Cookie（stdio：`M2K_COOKIE`；HTTP：`X-M2K-Cookie`；OAuth：登入頁貼上）。mail 前面有 SSO 閘門（oauth2-proxy）時，要貼**整串 Cookie**（含 `_oauth2_proxy_0`／`_1`），只貼 `key` 會被導去登入；`key` 不必貼，伺服器會拿閘門 cookie 加應用程式專用密碼自己換、過期自動重換。部署若設了 `M2K_REQUIRE_COOKIE=1`，OAuth 登入頁這欄是必填；若部署端放了共用閘門通行證（`/data/gate-cookie`），使用者什麼都不用貼，失效時工具會說「請通知管理者更新」。工具回「需要 webmail Cookie」時，照它的說明請使用者提供，或改用 webmail 使用者腳本。回「SSO 閘門沒接受」「無效或已過期」代表閘門 cookie 失效，請使用者重貼；但訊息若寫「共用 SSO 閘門 Cookie」「請通知管理者」，是部署端的通行證失效，使用者自己修不了，請他轉告管理者，不要叫他重貼。
- `find_group` 優先用 CardDAV 讀公司通訊錄的正式部門群組（應用程式專用密碼即可，需部署設
  `M2K_ADBID`）；未設或查無部門時退回「你參與過的定期會議與會者」（名單可能略舊，book 前
  讓使用者確認）。
- 群組信箱（部門名小寫@網域）只是**一個收件位址、不會展開成員**；要每人收到邀請並能回覆出席，
  必須把個別成員放進 attendees。`find_group` 會一併列出群組信箱並標註是否確實存在，可
  「群組信箱＋個別成員」一起帶入。純郵件群組（distribution list）本身仍無法展開成員。
- 看同事行程：`agenda`/`list_events`/`show_calendar` 帶 `person` 時，對方有分享就讀完整內容，
  沒分享就自動改用排程資料（只有時間、標題與出席狀態）；`others_agenda` 一律走排程資料。
  兩者都用帳密自動換 webmail session。只有換不到 session 時，`find_free_slots` 才會只算
  已分享者並列出未納入的人——務必轉達這份名單。
- 使用者腳本必須裝在 webmail（Tampermonkey），且新版 Chrome 需開「允許使用者指令碼」。
