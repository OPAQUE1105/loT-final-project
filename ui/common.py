"""两个窗口共用的连接栏、观测台视觉样式和主线程事件调度。"""
import os
from queue import Empty, Queue
import tkinter as tk
from tkinter import ttk
import webbrowser

from mqtt_auth import local_account
from processing import UNITS

NAMES = {"temperature": "温度", "humidity": "湿度", "pressure": "气压"}
SENSORS = {label: key for key, label in NAMES.items()}
COLORS = {"temperature": "#C84B31", "humidity": "#0B7A75", "pressure": "#255C99"}
CHANNEL_SOFT = {"temperature": "#FCEEEB", "humidity": "#E6F5F4", "pressure": "#E8F0FA"}

PALETTE = {
    "bg": "#EEF3F7",
    "surface": "#FFFFFF",
    "surface_2": "#E3ECF3",
    "border": "#CBD8E4",
    "ink": "#122334",
    "muted": "#566E85",
    "ok": "#0B7A75",
    "ok_soft": "#E6F5F4",
    "error": "#C0392B",
    "error_soft": "#FDECEB",
    "accent": "#255C99",
}


def display_value(row):
    sensor = row["type"]
    return f'{row["value"]} {UNITS[sensor]}'


def apply_observatory_style(root):
    """配置清爽的现代浅色气象观测台 ttk 样式。"""
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")

    root.configure(background=PALETTE["bg"])
    font_ui = ("Microsoft YaHei UI", 9)
    font_bold = ("Microsoft YaHei UI", 9, "bold")

    style.configure("Obs.TFrame", background=PALETTE["bg"])
    style.configure("ObsCard.TFrame", background=PALETTE["surface"])
    style.configure("ObsSoft.TFrame", background=PALETTE["surface_2"])

    style.configure("Obs.TLabel", background=PALETTE["bg"], foreground=PALETTE["ink"], font=font_ui)
    style.configure("ObsMuted.TLabel", background=PALETTE["bg"], foreground=PALETTE["muted"], font=font_ui)
    style.configure("ObsCard.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink"], font=font_ui)
    style.configure("ObsCardMuted.TLabel", background=PALETTE["surface"], foreground=PALETTE["muted"], font=font_ui)
    style.configure("ObsTitle.TLabel", background=PALETTE["surface"], foreground=PALETTE["ink"],
                    font=("Microsoft YaHei UI", 15, "bold"))
    style.configure("ObsSubtitle.TLabel", background=PALETTE["surface"], foreground=PALETTE["muted"],
                    font=("Microsoft YaHei UI", 8))
    style.configure("ObsStatus.TLabel", background=PALETTE["surface_2"], foreground=PALETTE["muted"],
                    font=font_bold, padding=(10, 4))
    style.configure("ObsNotice.TLabel", background=PALETTE["bg"], foreground=PALETTE["error"],
                    font=font_ui)

    style.configure("Obs.TEntry", fieldbackground="#F8FBFD", foreground=PALETTE["ink"],
                    bordercolor=PALETTE["border"], lightcolor=PALETTE["border"],
                    darkcolor=PALETTE["border"], padding=(6, 4))
    style.map("Obs.TEntry",
              fieldbackground=[("disabled", "#EDF2F6")],
              foreground=[("disabled", PALETTE["muted"])])

    style.configure("Obs.TCombobox", fieldbackground="#F8FBFD", foreground=PALETTE["ink"],
                    bordercolor=PALETTE["border"], arrowcolor=PALETTE["muted"], padding=(6, 4))

    style.configure("Obs.TButton", background=PALETTE["surface"], foreground=PALETTE["ink"],
                    bordercolor=PALETTE["border"], padding=(12, 5), font=font_bold)
    style.map("Obs.TButton",
              background=[("active", PALETTE["surface_2"]), ("disabled", "#F1F5F8")],
              foreground=[("disabled", "#9AAAB9")])

    style.configure("ObsPrimary.TButton", background=PALETTE["ok"], foreground="#FFFFFF",
                    bordercolor=PALETTE["ok"], padding=(14, 5), font=font_bold)
    style.map("ObsPrimary.TButton",
              background=[("active", "#096662"), ("disabled", "#9DCAC7")],
              foreground=[("disabled", "#EEF6F5")])

    style.configure("Obs.Treeview",
                    background=PALETTE["surface"],
                    fieldbackground=PALETTE["surface"],
                    foreground=PALETTE["ink"],
                    rowheight=28,
                    bordercolor=PALETTE["border"],
                    font=("Microsoft YaHei UI", 9))
    style.configure("Obs.Treeview.Heading",
                    background="#F0F5F9",
                    foreground=PALETTE["muted"],
                    bordercolor=PALETTE["border"],
                    padding=(8, 6),
                    font=font_bold)
    style.map("Obs.Treeview.Heading", background=[("active", PALETTE["surface_2"])])
    style.map("Obs.Treeview",
              background=[("selected", "#E2EEF8")],
              foreground=[("selected", PALETTE["ink"])])
    return style


class Window:
    def __init__(self, root, title, web_url="http://127.0.0.1:8765"):
        self.root = root
        self.web_url = web_url
        root.title(title)
        root.minsize(860, 560)
        apply_observatory_style(root)
        self.receiver = None
        self.events = Queue()
        self.session = 0

        self.fields = {
            "host": tk.StringVar(value="127.0.0.1"),
            "port": tk.StringVar(value="1883"),
            "username": tk.StringVar(value=os.getenv("MQTT_USERNAME", "")),
            "password": tk.StringVar(value=os.getenv("MQTT_PASSWORD", "")),
        }

        # 顶栏放在外层容器，保证 self.body 纯净可供子类自由 pack。
        header_card = tk.Frame(root, bg=PALETTE["surface"], bd=0,
                               highlightthickness=1, highlightbackground=PALETTE["border"])
        header_card.pack(fill="x", padx=14, pady=(12, 0))

        heading = tk.Frame(header_card, bg=PALETTE["surface"], padx=16, pady=12)
        heading.pack(fill="x")

        title_box = tk.Frame(heading, bg=PALETTE["surface"])
        title_box.pack(side="left")
        ttk.Label(title_box, text=title, style="ObsTitle.TLabel").pack(anchor="w")

        right_head = tk.Frame(heading, bg=PALETTE["surface"])
        right_head.pack(side="right")
        self.status = ttk.Label(right_head, text="未连接", style="ObsStatus.TLabel")
        self.status.pack(side="left", padx=(0, 8))
        self.button = ttk.Button(right_head, text="连接", command=self.toggle, style="ObsPrimary.TButton")
        self.button.pack(side="left", padx=(0, 6))
        self.settings_button = ttk.Button(right_head, text="设置", style="Obs.TButton",
                                          command=self.open_settings)
        self.settings_button.pack(side="left", padx=(0, 6))
        ttk.Button(right_head, text="网页端 ↗", style="Obs.TButton",
                   command=lambda: webbrowser.open(self.web_url)).pack(side="left")

        self.body = ttk.Frame(root, padding=(14, 10, 14, 14), style="Obs.TFrame")
        self.body.pack(fill="both", expand=True)

        self.notice = ttk.Label(self.body, style="ObsNotice.TLabel", wraplength=780)
        self.notice.pack(fill="x", pady=(0, 4))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.timer = root.after(50, self.poll)

    def open_settings(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("连接设置")
        dialog.configure(background=PALETTE["surface"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        frame = tk.Frame(dialog, bg=PALETTE["surface"], padx=18, pady=14)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        draft = {key: tk.StringVar(value=var.get()) for key, var in self.fields.items()}
        locked = self.receiver is not None
        for row, (key, label) in enumerate((
            ("host", "Broker 地址"), ("port", "端口"),
            ("username", "用户名（可选）"), ("password", "密码（可选）"),
        )):
            ttk.Label(frame, text=label, style="ObsCardMuted.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 12), pady=5)
            entry = ttk.Entry(frame, textvariable=draft[key], width=24,
                              show="*" if key == "password" else "",
                              style="Obs.TEntry")
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            if locked:
                entry.configure(state="disabled")

        hint_text = "请先断开连接后再修改设置" if locked else "本机 127.0.0.1:1883 留空账号密码可自动使用项目只读账号。"
        msg_var = tk.StringVar(value=hint_text)
        msg_label = tk.Label(frame, textvariable=msg_var, bg=PALETTE["surface"],
                             fg=PALETTE["muted"], font=("Microsoft YaHei UI", 8),
                             wraplength=280, justify="left")
        msg_label.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 8))

        def save():
            host = draft["host"].get().strip()
            if not host:
                msg_var.set("请输入 Broker 地址。")
                msg_label.configure(fg=PALETTE["error"])
                return
            password = draft["password"].get()
            username = draft["username"].get()
            if password and not username:
                msg_var.set("填写密码时请同时填写用户名。")
                msg_label.configure(fg=PALETTE["error"])
                return
            try:
                port = int(draft["port"].get())
                if not 1 <= port <= 65535:
                    raise ValueError
            except ValueError:
                msg_var.set("端口应为 1 到 65535 的整数。")
                msg_label.configure(fg=PALETTE["error"])
                return
            self.fields["host"].set(host)
            self.fields["port"].set(str(port))
            self.fields["username"].set(username)
            self.fields["password"].set(password)
            dialog.destroy()

        btns = tk.Frame(frame, bg=PALETTE["surface"])
        btns.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(btns, text="取消", style="Obs.TButton", command=dialog.destroy).pack(side="left", padx=(0, 8))
        save_btn = ttk.Button(btns, text="保存设置", style="ObsPrimary.TButton", command=save)
        save_btn.pack(side="left")
        if locked:
            save_btn.state(["disabled"])

    def toggle(self):
        self.session += 1
        self.notice.configure(text="")
        if self.receiver:
            self.receiver.stop()
            self.receiver = None
            self.status.configure(text="已断开", foreground=PALETTE["muted"],
                                  background=PALETTE["surface_2"])
        else:
            options = {key: entry.get() for key, entry in self.fields.items()}
            options["host"] = options["host"].strip()
            if not options["host"]:
                return self.notice.configure(text="请在「设置」中输入 Broker 地址")
            if options["password"] and not options["username"]:
                return self.notice.configure(text="请在「设置」中使用密码时填写用户名")
            try:
                options["port"] = int(options["port"])
                if not 1 <= options["port"] <= 65535:
                    raise ValueError
            except ValueError:
                return self.notice.configure(text="请在「设置」中将端口设为 1 到 65535 的整数")
            session = self.session
            events = self.events
            try:
                options["username"], options["password"] = local_account(**options, role="reader")
                self.receiver = self.make_receiver(
                    **options,
                    on_status=lambda state, detail: events.put((session, "status", (state, detail))),
                    on_error=lambda error: events.put((session, "error", error)),
                    on_reading=lambda row: events.put((session, "reading", row)),
                )
                self.receiver.start()
            except Exception as exc:
                if self.receiver:
                    self.receiver.stop()
                self.receiver = None
                self.session += 1
                return self.notice.configure(text=str(exc))
        self.button.configure(text="断开连接" if self.receiver else "连接",
                              style="Obs.TButton" if self.receiver else "ObsPrimary.TButton")

    def poll(self):
        for _ in range(250):
            try:
                session, kind, payload = self.events.get_nowait()
            except Empty:
                break
            if session is not None and session != self.session:
                continue
            if kind == "status":
                state, detail = payload
                fg = {"connected": PALETTE["ok"], "error": PALETTE["error"]}.get(state, PALETTE["muted"])
                bg = {"connected": PALETTE["ok_soft"], "error": PALETTE["error_soft"]}.get(state, PALETTE["surface_2"])
                self.status.configure(text=detail, foreground=fg, background=bg)
                if state == "connected":
                    self.notice.configure(text="")
            elif kind == "error":
                self.notice.configure(text=payload)
            else:
                self.handle_event(kind, payload)
        self.timer = self.root.after(50, self.poll)

    def close(self):
        self.root.after_cancel(self.timer)
        if self.receiver:
            self.receiver.stop()
        self.root.destroy()
