"""webss_monitor 开发验证脚本（非交付物）。

验证：模块导入（相对路径解析）、URL 命中规则、关键字提取、
XPath 解析（含 watch?v= 尾部杂字符）、全链路翻页采集、本地查重。
"""
import http.server
import os
import shutil
import sys
import tempfile
import threading
import urllib.parse
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

# 本地测试不走系统代理
for var in ("http_proxy", "https_proxy", "all_proxy",
            "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
    os.environ.pop(var, None)
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["NO_PROXY"] = "127.0.0.1,localhost"

# 免去真实延迟
import time
time.sleep = lambda s: None

import webss_monitor as wm  # noqa: E402


def wrap_items(items):
    """按用户给定的 XPath 层级结构构造一页搜索结果 HTML。

    /html/body/div[1]/div[3]/div/div[3]/div/div/div[1]/div/a
    """
    cards = "".join(
        f'<div><a href="/watch?v={v}">标题 {v}</a></div>' for v in items)
    return (
        "<html><body>"
        "<div><div></div><div></div><div>"     # body/div[1]/div[3]
        "<div>"                                 # div
        "<div></div><div></div><div>"           # div[3]
        "<div>"                                 # div
        "<div>"                                 # div
        f"<div>{cards}</div>"                   # div[1] 结果容器
        "</div></div></div></div></div></body></html>"
    )


# ---------------- 1. URL 命中规则 ---------------- #
assert wm.SEARCH_URL_PATTERN.match("https://webss.me/search?query=abc")
assert wm.SEARCH_URL_PATTERN.match("http://webss.me/search?query=abc")
assert not wm.SEARCH_URL_PATTERN.match("https://other.com/search?query=abc")
assert not wm.SEARCH_URL_PATTERN.match("webss.me/search?query=abc")
assert not wm.SEARCH_URL_PATTERN.match("https://webss.me/watch?v=1")
print("1. URL 命中规则 OK")

# ---------------- 2. 关键字提取 ---------------- #
assert wm.extract_keyword("https://webss.me/search?query=%E7%8C%AB%E7%89%87") == "猫片"
assert wm.extract_keyword("https://webss.me/search?query=abc&page=2") == "abc"
assert wm.extract_keyword("https://webss.me/search?query=") is None
print("2. 关键字提取 OK")

# ---------------- 3. XPath 解析（含尾部杂字符） ---------------- #
page = wrap_items(["111", "222", "333&list=xyz"])
result = wm.WebssSearchParser().parse_page(page, "https://webss.me/search?query=x&page=1")
assert [i["vid"] for i in result.items] == ["111", "222", "333"], result.items
assert wm.WebssSearchParser().parse_page(wrap_items([]), "u").items == []
# 无 watch?v= 的 a 标签被跳过
page2 = wrap_items([]).replace("<div></div>", '<div><a href="/about">关于</a></div>', 1)
assert wm.WebssSearchParser().parse_page(page2, "u").items == []
print("3. XPath 解析 OK（每页数量自适应、杂字符容错）")

# ---------------- 4. 全链路：翻页采集 ---------------- #
pages = {1: wrap_items(["111", "222", "333&list=xyz"]), 2: wrap_items(["444"])}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        self.server.requests.append(qs)
        page = int(qs.get("page", ["1"])[0])
        html = pages.get(page, wrap_items([]))  # 超出末页 → 空页
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
httpd.requests = []
threading.Thread(target=httpd.serve_forever, daemon=True).start()

state_dir = tempfile.mkdtemp()
config = wm.ScrapeConfig(
    search_url_template=(
        f"http://127.0.0.1:{httpd.server_address[1]}/search"
        f"?query={{keyword}}&page={{page}}"),
    state_dir=state_dir)
fetcher = wm.TieredFetcher(config)
scraper = wm.SearchScraper(config, wm.WebssSearchParser(), fetcher=fetcher)
vids = [item["vid"] for item in scraper.search("测试")]
fetcher.close()
httpd.shutdown()
httpd.server_close()
shutil.rmtree(state_dir, ignore_errors=True)

assert vids == ["111", "222", "333", "444"], vids
assert [r["page"][0] for r in httpd.requests] == ["1", "2", "3"]  # 第3页空结果停止
assert httpd.requests[0]["query"][0] == "测试"  # 关键字正确编码并传到服务端
print("4. 全链路翻页采集 OK（3 页：3+1 条，空页自动停止）")

# ---------------- 5. 本地查重 ---------------- #
local_dir = tempfile.mkdtemp()
Path(local_dir, "111-1808.txt").write_text("x", encoding="utf-8")
Path(local_dir, "notes_222_v2.txt").write_text("x", encoding="utf-8")
Path(local_dir, "other.doc").write_text("x", encoding="utf-8")

monitor = wm.ClipboardMonitor([local_dir])
existing, remaining = monitor.filter_existing(["111", "222", "999", "111"])
assert existing == ["111", "222"], existing   # 222 命中模糊规则 notes_222_v2.txt
assert remaining == ["999"], remaining          # 重复的 111 已在上游去重，这里不重复计入
shutil.rmtree(local_dir, ignore_errors=True)
print("5. 本地查重 OK（模糊规则与 search 文件一致）")

# ---------------- 6. 实例方法冒烟（不弹窗） ---------------- #
monitor2 = wm.ClipboardMonitor([local_dir])
assert monitor2.busy is False
assert wm.ClipboardMonitor([local_dir])._run_search_task  # 方法存在
print("6. 冒烟 OK")

print("\n全部验证通过 ✔")
