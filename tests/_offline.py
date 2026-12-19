"""離線測試的防護：擋掉任何對外連線，有人連出去就讓整支測試失敗。

為什麼要有這個：離線測試只要漏 stub 一個網路呼叫，就會拿假帳密真的去連公司 webmail。
程式碼通常會把連線錯誤當成「登入失敗」處理，測試照樣綠燈，沒人發現（find_free_slots
那段就這樣在 CI 每次都對外送登入請求）。這裡在連線前就擋下，並在結束時以非零結束碼收尾，
讓漏掉的 stub 一定看得到。

用法：測試檔最前面（import 被測模組之前）`import _offline`。只放行 loopback。
"""
import atexit
import os
import sys
import traceback

_LOCAL = {"127.0.0.1", "::1", "localhost", "", None}
_violations = []
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 有代理時，連線會先連到本機的代理，下面的檢查看不到真正的目的地；測試行程裡一律不走代理
for _k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(_k, None)


def _block(target):
    # 只列 repo 自己的程式碼那幾層（套件內部的幾十層看了也找不到是哪個測試漏 stub）
    frames = [f for f in traceback.extract_stack()[:-2]
              if f.filename.startswith(_ROOT) and not f.filename.endswith("_offline.py")]
    where = "".join(traceback.format_list(frames[-6:]))
    _violations.append((target, where))
    raise OSError("離線測試不准對外連線：%s" % (target,))


def _hook(event, args):
    if event == "socket.getaddrinfo":
        if args[0] not in _LOCAL and not (isinstance(args[0], bytes) and args[0] in (b"127.0.0.1", b"localhost")):
            _block(args[0])
    elif event == "socket.connect":
        addr = args[1]
        if isinstance(addr, tuple) and addr and addr[0] not in _LOCAL:
            _block(addr[0])


def _report():
    if not _violations:
        return
    sys.stdout.flush()
    print("\nFAIL 離線測試試圖對外連線 %d 次（漏 stub 網路呼叫）：" % len(_violations), file=sys.stderr)
    for target, where in _violations[:5]:
        print("  → %s\n%s" % (target, where), file=sys.stderr)
    sys.stderr.flush()
    os._exit(1)


sys.addaudithook(_hook)
atexit.register(_report)
