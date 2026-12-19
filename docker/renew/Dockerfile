# m2k-gate-renew：無人值守重拿共用 SSO 閘門通行證的 sidecar，與對外服務的 m2k-calendar 主容器分開。
# 只有這個容器拿得到解密金鑰（M2K_RENEW_KEY）；主容器完全不知道密碼或 TOTP 金鑰的存在。
#
# 建置（從 repo 根目錄，context 是根目錄，因為要 COPY scripts/ 與 src/m2kcal.py 等）：
#   docker build -f docker/renew/Dockerfile -t m2k-gate-renew .
#
# 執行時掛兩個 volume（見 docs/deploy-nas.md）：
#   /secret   只有這個容器用，放 seal_renew_secret.py 產生的 renew.enc，以及它自己記的 renew-expiry（要可寫）
#   /data     與 m2k-calendar 主容器共用，寫入 gate-cookie（共用的只有結果，不是帳密）
# 環境變數見 scripts/auto_renew_gate_cookie.py 檔頭。
FROM python:3.12-slim

WORKDIR /app
COPY docker/renew/requirements.txt .
# 瀏覽器裝進套件目錄本身（而非預設的 ~/.cache），不然 build 時用 root 裝好，
# 之後用非 root 的 renew 使用者執行時因為家目錄不同、找不到瀏覽器執行檔
ENV PLAYWRIGHT_BROWSERS_PATH=0
RUN apt-get update && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends libatomic1 \
 && pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium \
 && apt-get clean && rm -rf /var/lib/apt/lists/*

# gate_cookie_lib 的 pick_gate／gate_expiry 要跟主服務用同一套 gate_cookie() 格式驗證，
# 不要各自長出一份不一致的規則；m2kcal.py 頂層只 import 標準函式庫與它拆出去的 m2k_*.py
# （同樣只用標準函式庫），這幾個檔都要一起 COPY，拉進來不會多裝別的套件
COPY src/m2kcal.py src/m2k_core.py src/m2k_ics.py src/m2k_render.py src/m2k_guard.py src/m2k_webmail.py src/
COPY scripts/gate_cookie_lib.py scripts/secret_seal.py scripts/atomic_file.py scripts/totp.py \
     scripts/auto_renew_gate_cookie.py scripts/

# UID 要跟主容器一樣（10001）：共用的 /data 與 gate-cookie 是主容器的使用者建的、權限 600，
# 用別的 UID 寫不進去（實測 PermissionError: /data/gate-cookie.new）
RUN useradd -r -u 10001 renew && mkdir -p /secret && chown renew /secret
USER renew

ENTRYPOINT ["python3", "scripts/auto_renew_gate_cookie.py"]
