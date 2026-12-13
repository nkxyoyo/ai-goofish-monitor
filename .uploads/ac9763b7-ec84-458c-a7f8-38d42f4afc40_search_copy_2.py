import os
import time
import pyperclip
from pathlib import Path
import winsound
import threading
from plyer import notification
import tkinter as tk
from tkinter import scrolledtext

class ClipboardMonitor:
    def __init__(self, search_paths):
        self.search_paths = search_paths
        self.last_clipboard_content = ""
        
        self.window_positions = []  # 记录窗口位置
        self.active_windows = []  # 记录活动窗口
        self.window_lock = threading.Lock()  # 线程锁保护窗口列表
    def search_file(self, filename):
        """在指定路径中搜索文件，返回所有匹配的文件列表"""
        found_files = []
        for search_path in self.search_paths:
            path = Path(search_path)
            if not path.exists():
                continue
            
            # # 搜索文件（精确匹配）
            # for file in path.rglob(filename):
            #     if file.is_file() and file not in found_files:
            #         found_files.append(file)
            
            # 也检查文件名是否包含剪贴板内容（模糊匹配）
            for file in path.rglob('*' + filename + '*'):
                if file.is_file() and file not in found_files:
                    found_files.append(file)
        
        return found_files
    
    #系统通知
    # def show_notification(self, title, message):
    #     """显示通知的替代方法"""
    #     def _notify():
    #         try:
    #             # 使用 plyer 库显示通知（跨平台，更稳定）
    #             notification.notify(
    #                 title=title,
    #                 message=message,
    #                 timeout=3  # 显示3秒
    #             )
    #         except Exception as e:
    #             # 如果 plyer 失败，回退到其他方法
    #             print(f"通知错误: {e}")
    #             # 播放声音提醒
    #             winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                
    #             # 在控制台打印提醒
    #             print(f"\n=== {title} ===")
    #             print(message)
    #             print("=" * 40)
    #      # 在独立线程中运行通知
    #     thread = threading.Thread(target=_notify)
    #     thread.daemon = True
    #     thread.start()

    #自定义弹窗
    def show_notification(self, title, message):
        # 播放声音提示
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except:
            pass  # 如果声音播放失败则忽略
        
        def create_custom_window():
            window = tk.Tk()
            window.title(title)
            
            # 计算所需窗口尺寸
            base_width = 420
            base_height = 30  # 基础高度（标题和按钮区域）
            line_height = 15  # 每行文字的高度
            
            # 更准确地计算实际需要显示的行数
            def calculate_actual_lines(text, max_width_chars):
                lines = 0
                for line in text.split('\n'):
                    if not line:  # 空行
                        lines += 1
                    else:
                        # 计算这一行需要多少显示行
                        # 估算每行能容纳的字符数
                        lines_needed = (len(line) // max_width_chars) + 1
                        lines += lines_needed
                return max(1, lines)  # 至少1行

            # 计算实际行数（考虑换行）
            max_chars_per_line = 60  # 估算每行大约能显示的字符数
            lines = calculate_actual_lines(message, max_chars_per_line)
            print(lines)
            message_height = min(lines * line_height, 400)  # 限制最大高度
            # 计算总窗口高度
            total_height = base_height + message_height
            window.configure(bg='#E8F4FD')
            
            # 获取屏幕尺寸
            screen_width = window.winfo_screenwidth()
            screen_height = window.winfo_screenheight()
            
           # 计算右下角位置，适当调整间距
            with self.window_lock:
                window_index = len(self.active_windows)
                
                # 计算基础y坐标
                y = screen_height - int(total_height + 35) * (window_index + 1)
                
                # 确保窗口不会超出屏幕底部
                if y + total_height > screen_height:
                    y = screen_height - total_height - 10  # 留一点边距
                
                # 确保窗口不会超出屏幕上部
                y = max(10, y)
                
                x = screen_width - base_width - 10
            
            window.geometry(f"{base_width}x{int(total_height)}+{x}+{y}")
            window.attributes('-topmost', True)
            window.resizable(False, False)
            
            # 创建内容框架，减少内边距
            content_frame = tk.Frame(window, bg='#E8F4FD', padx=8, pady=6)
            content_frame.pack(fill='both', expand=True)
            
            # 标题标签，减少上下边距
            title_label = tk.Label(
                content_frame,
                text=title,
                bg='#E8F4FD',
                fg='#1976D2',
                font=('Arial', 11, 'bold'),
                anchor='w'
            )
            title_label.pack(fill='x', pady=(0, 5))
            
             # 消息标签（使用滚动文本框以适应长消息）
            if lines > 1:  # 如果行数较多，使用滚动文本框
                text_area = scrolledtext.ScrolledText(
                    content_frame,
                    bg='#E8F4FD',
                    fg='#444444',
                    font=('Arial', 9),
                    wrap=tk.WORD,
                    height=10,
                    borderwidth=0,
                    highlightthickness=0
                )
                text_area.insert(tk.END, message)
                text_area.configure(state='disabled')
                text_area.pack(fill='both', expand=True, pady=(0, 5))
            else:  # 否则使用普通标签
                message_label = tk.Label(
                    content_frame,
                    text=message,
                    bg='#E8F4FD',
                    fg='#444444',
                    font=('Arial', 9),
                    wraplength=400,
                    justify='left',
                    anchor='nw'
                )
                message_label.pack(fill='both', expand=True, pady=(0, 5))
            
            # 底部按钮框架，减少边距
            button_frame = tk.Frame(content_frame, bg='#E8F4FD')
            button_frame.pack(fill='x', pady=(5, 0))
            
            # 关闭按钮
            def close_window():
                with self.window_lock:
                    if window in self.active_windows:
                        self.active_windows.remove(window)
                window.destroy()
            
            # close_btn = tk.Button(
            #     button_frame, 
            #     text="关闭", 
            #     command=close_window,
            #     font=('Arial', 9),
            #     bg='#BBDEFB',
            #     fg='#1976D2',
            #     relief='flat',
            #     padx=6,
            #     pady=1
            # )
            # close_btn.pack(side='right')
            
            # 自动关闭
            exist_time = 10000
            if(len(message) > 100):
                exist_time = 20000
            window.after(exist_time, close_window)
            
            # 添加到活动窗口列表
            with self.window_lock:
                self.active_windows.append(window)
            
            # 窗口关闭时的清理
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
    

    def check_clipboard(self):
        """检查剪贴板内容"""
        try:
            current_content = pyperclip.paste().strip()
            
            # 如果剪贴板内容发生变化且不为空
            if current_content and current_content != self.last_clipboard_content:
                self.last_clipboard_content = current_content
                print(f"检测到新内容: '{current_content}'")
                
                # 搜索文件
                found_files = self.search_file(current_content)
                
                if found_files:
                    print(f"找到 {current_content} 关联的 {len(found_files)} 个文件:")
                    notification = ""
                    for i, found_file in enumerate(found_files, 1):
                        notification += f"{i}. [文件名:{found_file.name}] [路径: {found_file.parent}]\n"
                    # 显示通知
                    self.show_notification(
                        f"找到 {current_content} 关联的 {len(found_files)} 个文件！",
                        # f"找到文件: {found_file.name}\n路径: {found_file.parent}"
                        notification
                    )
                    print(f"找到文件: {notification}")
                else:
                    print(f"未找到文件{current_content}\n")
        except Exception as e:
            print(f"错误: {e}")
    
    #原始轮训式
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
    # 设置要搜索的路径（请修改为您需要的路径）
    search_paths = [
        r"C:/Users/xiepy/Downloads",  # 示例路径，请修改
        r"H:",  # 示例路径，请修改
        r"D:/新建文件夹 (2)",r"K:/"
    ]
    
    # 创建监控器并启动
    monitor = ClipboardMonitor(search_paths)
    monitor.start_monitoring()

    # #测试搜索方法
    # result = monitor.search_file("114403")
    # if result:
    #     print(f"  ✓ 找到文件: {result}")
    # else:
    #     print(f"  ✗ 未找到文件")