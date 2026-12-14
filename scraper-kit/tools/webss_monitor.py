"""webss.me 搜索结果本地查重工具（基于 scraper-kit）。

功能：监控剪贴板；检测到 webss.me/search?query= 链接时，调用 scraper-kit
抓取全部页的目标信息（a 标签 href 中 watch?v= 之后的数字串），
在本地目录列表中按 search 文件的模糊匹配规则排除已存在的结果，
弹窗展示剩余结果列表，以及已存在 / 不存在的数量。

结构与用法参考 search_copy_2.py，保持一致，方便阅读。
"""
import logging
import re
import sys
import time
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pyperclip
import tkinter as tk
from tkinter import scrolledtext
from lxml import html as lxml_html

try:
    import winsound
except ImportError:  # 非 Windows 环境无声音提示
    winsound = None


# ---------------------------------------------------------------- #
# scraper_kit 导入：init 文件相对本程序为 ../../scraper-kit/scraper-kit。
# 为兼容连字符/下划线两种目录名（scraper-kit / scraper_kit），
# 按候选顺序解析，找到即导入，调用方式与常规 import 完全一致。
# ---------------------------------------------------------------- #

def _import_scraper_kit():
    base = Path(__file__).resolve().parent
    candidates = [
        base / "../../scraper-kit/scraper-kit",   # 用户给定路径（连字符目录名）
        base / "../../scraper-kit/scraper_kit",   # 下划线包目录
        base / "../../scraper-kit",               # 项目根目录（内含 scraper_kit/）
    ]
    if "scraper_kit" in sys.modules:
        return sys.modules["scraper_kit"]
    import importlib.util
    for cand in candidates:
        cand = cand.resolve()
        if not cand.is_dir():
            continue
        init = cand / "__init__.py"
        if init.is_file() and cand.name.isidentifier():
            sys.path.insert(0, str(cand.parent))
            import scraper_kit
            return scraper_kit
        if init.is_file():
            # 目录名带连字符不是合法模块名，用 importlib 按文件位置加载
            spec = importlib.util.spec_from_file_location(
                "scraper_kit", init, submodule_search_locations=[str(cand)])
            module = importlib.util.module_from_spec(spec)
            sys.modules["scraper_kit"] = module
            spec.loader.exec_module(module)
            return module
        if (cand / "scraper_kit" / "__init__.py").is_file():
            sys.path.insert(0, str(cand))
            import scraper_kit
            return scraper_kit
    raise ImportError("找不到 scraper_kit 包，请检查本程序与 scraper-kit 的相对目录布局")


scraper_kit = _import_scraper_kit()
from scraper_kit import (  # noqa: E402
    ChallengeBlockedError,
    PageParse,
    ScrapeConfig,
    SearchPageParser,
    SearchScraper,
    TieredFetcher,
)


# ---------------------------- 配置区 ---------------------------- #

# 剪贴板命中规则：以 http(s)://webss.me/search?query= 开头
SEARCH_URL_PATTERN = re.compile(r"^https?://webss\.me/search\?query=")

# 搜索页 URL 模板（页码参数名如与实际不符，改这里即可）
SEARCH_URL_TEMPLATE = "https://webss.me/search?query={keyword}&page={page}"

# 每条结果的 XPath（用户提供的完整路径；最后的 /div/a 会自动匹配
# 容器下全部 div 子节点（div[1]..div[59]）里的 a 标签，即每页全部结果）
RESULT_XPATH = "/html/body/div[1]/div[3]/div/div[3]/div/div/div[1]/div/a"

# scraper-kit 的 Cookie 状态目录（放在本程序旁边）
STATE_DIR = str(Path(__file__).resolve().parent / ".scraper_state")

# 本地代理：浏览器能访问但本程序连不上时，几乎都是浏览器走了系统代理
# 而 curl 直连。把你的代理地址填到这里（常见端口：Clash 7890、
# v2rayN http 10809、SSR 1080）。填好后 Tier1/Tier2/手动验证全程走代理。
PROXY = None  # 例："http://127.0.0.1:7890"；不走代理保持 None

# 真浏览器模式（终极反封锁）：连接你自己启动的 Chrome。用法：
#   1) 完全退出 Chrome（托盘也退掉）
#   2) Win+R 执行：
#      "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222
#   3) 下面填 CDP_URL = "http://127.0.0.1:9222"
# 组件会在该浏览器的新标签页里访问目标站（100% 真实指纹），仅同步
# 目标站的 Cookie。不需要时保持 None。
CDP_URL = None  # 例："http://127.0.0.1:9222"

# 翻页间隔（秒，区间内随机）。调小可加速，但间隔越小越容易被
# Cloudflare 盯上（429 限流/挑战概率上升）。参考：
#   稳妥：(1.0, 3.0)    激进：(0.5, 1.5)   默认：(3.0, 8.0)
PAGE_DELAY_RANGE = (3.0, 8.0)


# ------------------------- 解析器 ------------------------- #

class WebssSearchParser(SearchPageParser):
    """webss.me 搜索页解析：按 XPath 取每页全部结果，提取 watch?v= 之后的数字串。"""

    def parse_page(self, html, url):
        tree = lxml_html.fromstring(html)
        items = []
        for a in tree.xpath(RESULT_XPATH):
            href = a.get("href") or ""
            if "watch?v=" not in href:
                continue  # 跳过不是目标结果的链接
            # 先取 href，再按 watch?v= 分隔取后一个元素
            tail = href.split("watch?v=", 1)[1]
            m = re.search(r"\d+", tail)  # 目标信息为一串纯数字
            if m:
                items.append({"vid": m.group()})
        return PageParse(items=items)


def extract_keyword(url):
    """从剪贴板的搜索链接中取出 query 关键字。"""
    qs = parse_qs(urlparse(url).query)
    return (qs.get("query") or [None])[0]


class ClipboardMonitor:
    def __init__(self, search_paths):
        self.search_paths = search_paths
        self.last_clipboard_content = ""

        self.window_positions = []  # 记录窗口位置
        self.active_windows = []     # 记录活动窗口
        self.window_lock = threading.Lock()  # 线程锁保护窗口列表

        self.busy = False  # 是否有采集任务进行中

    # ------------------ 本地文件搜索（规则同 search 文件） ------------------ #

    def collect_filenames(self):
        """遍历所有搜索路径，收集全部文件名（一次遍历，后续逐条比对）。"""
        names = []
        for search_path in self.search_paths:
            path = Path(search_path)
            if not path.exists():
                continue
            for file in path.rglob('*'):
                if file.is_file():
                    names.append(file.name)
        return names

    def filter_existing(self, vids):
        """按 search 文件的模糊规则（文件名包含目标串）拆分已存在/不存在。

        内部先对目标去重保序（同一目标跨页重复出现只算一次）。
        """
        names = self.collect_filenames()
        seen = set()
        unique = [v for v in vids if not (v in seen or seen.add(v))]
        existing, remaining = [], []
        for vid in unique:
            if any(vid in name for name in names):
                existing.append(vid)
            else:
                remaining.append(vid)
        return existing, remaining

    # ------------------ 自定义弹窗（与 search 文件一致） ------------------ #

    def show_notification(self, title, message):
        # 播放声音提示
        try:
            if winsound:
                winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            pass  # 如果声音播放失败则忽略

        def create_custom_window():
            window = tk.Tk()
            window.title(title)

            base_width = 420
            base_height = 30   # 基础高度（标题和按钮区域）
            line_height = 15   # 每行文字的高度

            def calculate_actual_lines(text, max_width_chars):
                lines = 0
                for line in text.split('\n'):
                    if not line:  # 空行
                        lines += 1
                    else:
                        lines_needed = (len(line) // max_width_chars) + 1
                        lines += lines_needed
                return max(1, lines)

            max_chars_per_line = 60
            lines = calculate_actual_lines(message, max_chars_per_line)
            message_height = min(lines * line_height, 400)
            total_height = base_height + message_height
            window.configure(bg='#E8F4FD')

            screen_width = window.winfo_screenwidth()
            screen_height = window.winfo_screenheight()

            with self.window_lock:
                window_index = len(self.active_windows)
                y = screen_height - int(total_height + 35) * (window_index + 1)
                if y + total_height > screen_height:
                    y = screen_height - total_height - 10
                y = max(10, y)
                x = screen_width - base_width - 10

            window.geometry(f"{base_width}x{int(total_height)}+{x}+{y}")
            window.attributes('-topmost', True)
            window.resizable(False, False)

            content_frame = tk.Frame(window, bg='#E8F4FD', padx=8, pady=6)
            content_frame.pack(fill='both', expand=True)

            title_label = tk.Label(
                content_frame, text=title, bg='#E8F4FD', fg='#1976D2',
                font=('Arial', 11, 'bold'), anchor='w')
            title_label.pack(fill='x', pady=(0, 5))

            if lines > 1:  # 行数较多时使用滚动文本框
                text_area = scrolledtext.ScrolledText(
                    content_frame, bg='#E8F4FD', fg='#444444',
                    font=('Arial', 9), wrap=tk.WORD, height=10,
                    borderwidth=0, highlightthickness=0)
                text_area.insert(tk.END, message)
                text_area.configure(state='disabled')
                text_area.pack(fill='both', expand=True, pady=(0, 5))
            else:
                message_label = tk.Label(
                    content_frame, text=message, bg='#E8F4FD', fg='#444444',
                    font=('Arial', 9), wraplength=400, justify='left', anchor='nw')
                message_label.pack(fill='both', expand=True, pady=(0, 5))

            button_frame = tk.Frame(content_frame, bg='#E8F4FD')
            button_frame.pack(fill='x', pady=(5, 0))

            def close_window():
                with self.window_lock:
                    if window in self.active_windows:
                        self.active_windows.remove(window)
                window.destroy()

            # 自动关闭
            exist_time = 10000
            if len(message) > 100:
                exist_time = 20000
            window.after(exist_time, close_window)

            with self.window_lock:
                self.active_windows.append(window)

            def on_closing():
                with self.window_lock:
                    if window in self.active_windows:
                        self.active_windows.remove(window)
                window.destroy()

            window.protocol("WM_DELETE_WINDOW", on_closing)
            window.mainloop()

        thread = threading.Thread(target=create_custom_window)
        thread.daemon = True
        thread.start()

    # ------------------ 采集与查重主流程 ------------------ #

    def check_clipboard(self):
        """检查剪贴板内容"""
        try:
            current_content = pyperclip.paste().strip()

            # 如果剪贴板内容发生变化且不为空
            if current_content and current_content != self.last_clipboard_content:
                self.last_clipboard_content = current_content
                print(f"检测到新内容: '{current_content}'")

                if SEARCH_URL_PATTERN.match(current_content):
                    self.handle_search_url(current_content)
                else:
                    print("非 webss.me 搜索链接，忽略")
        except Exception as e:
            print(f"错误: {e}")

    def handle_search_url(self, url):
        """命中目标链接：后台线程执行采集查重，避免阻塞剪贴板监控。"""
        if self.busy:
            print("已有采集任务进行中，跳过本次")
            return
        self.busy = True
        thread = threading.Thread(target=self._run_search_task, args=(url,))
        thread.daemon = True
        thread.start()

    def _run_search_task(self, url):
        keyword = extract_keyword(url)
        try:
            if not keyword:
                self.show_notification("链接无效", "无法从链接中解析搜索关键字（query 参数）")
                return
            print(f"开始采集：关键字 '{keyword}'（翻页间隔 3-8 秒，请耐心等待）")
            config = ScrapeConfig(search_url_template=SEARCH_URL_TEMPLATE,
                                 state_dir=STATE_DIR, proxy=PROXY,
                                 page_delay_range=PAGE_DELAY_RANGE,
                                 cdp_url=CDP_URL)
            fetcher = TieredFetcher(config)
            scraper = SearchScraper(config, WebssSearchParser(), fetcher=fetcher)
            try:
                vids = [item["vid"] for item in scraper.search(keyword)]
            except ChallengeBlockedError:
                # Cloudflare 验证未自动通过：弹浏览器手动点一次，再重试
                print("Cloudflare 验证未通过，弹出浏览器等待手动验证...")
                fetcher.solve_challenge_manually(url)
                vids = [item["vid"] for item in scraper.search(keyword)]

            if not vids:
                self.show_notification(f"搜索：{keyword}", "未获取到任何结果（0 条）")
                return

            print(f"共获取 {len(vids)} 条结果，正在本地目录中查重...")
            existing, remaining = self.filter_existing(vids)
            print(f"已存在 {len(existing)} 个：{existing}")
            print(f"不存在 {len(remaining)} 个：{remaining}")

            message = "\n".join(
                f"{i}. {vid}" for i, vid in enumerate(remaining, 1)
            ) or "（无剩余结果，全部已存在）"
            self.show_notification(
                f"搜索完成：已存在 {len(existing)} 个，不存在 {len(remaining)} 个",
                message)
        except ChallengeBlockedError as e:
            self.show_notification("Cloudflare 验证未通过", str(e))
        except Exception as e:
            print(f"错误: {e}")
            self.show_notification("采集失败", f"{e.__class__.__name__}: {e}")
        finally:
            self.busy = False

    # ------------------ 轮询监控（与 search 文件一致） ------------------ #

    def start_monitoring(self, interval=1):
        """开始监控剪贴板"""
        print("开始监控剪贴板...")
        print("按下 Ctrl+C 停止程序")

        try:
            while True:
                self.check_clipboard()
                time.sleep(interval)
        except KeyboardInterrupt:
            print("\n程序已停止")


if __name__ == "__main__":
    # 打开组件日志：能看到命中的 Tier、Chrome 是否可用、引擎选择等信息
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    # 设置要搜索的路径（请修改为您需要的路径）
    search_paths = [
        r"C:/Users/xiepy/Downloads",  # 示例路径，请修改
        r"H:",                          # 示例路径，请修改
        r"D:/新建文件夹 (2)", r"K:/"
    ]

    monitor = ClipboardMonitor(search_paths)
    monitor.start_monitoring()
