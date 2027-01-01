import ctypes
import logging
from pathlib import Path
import sys
import tkinter as tk
from tkinter import font, messagebox, ttk

from . import APP_NAME
from .config import Settings, load_config
from .viewmodel import MODES, window_geometry


BACKGROUND = "#f1f4fa"
CARD = "#ffffff"
INK = "#172543"
MUTED = "#596b85"
EDGE = "#dce3ef"
ACCENT = "#4358cb"
TINT = "#edf0ff"
MASK = "●"


def find_icon() -> Path | None:
    if getattr(sys, "frozen", False):
        directories = [Path(sys.executable).parent]
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            directories.append(Path(bundle))
    else:
        directories = [Path(__file__).resolve().parents[1]]

    for directory in directories:
        for name in ("YuanxiAPI.ico", "app.ico", "assets/YuanxiAPI.ico"):
            candidate = directory / name
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    return None


def set_window_icon(root: tk.Tk) -> None:
    if sys.platform != "win32":
        return
    try:
        icon = find_icon()
        if icon is None:
            return
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YuanxiAPI.Desktop")
        except (AttributeError, OSError):
            pass
        root.iconbitmap(default=str(icon))
    except (OSError, RuntimeError, ValueError, tk.TclError):
        pass


def enable_dpi() -> None:
    if sys.platform == "win32":
        try:
            if ctypes.windll.user32.SetProcessDpiAwarenessContext(-4):
                return
        except (AttributeError, OSError):
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


def theme(root: tk.Tk) -> float:
    if sys.platform == "win32":
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(root.winfo_id())
            if dpi:
                root.tk.call("tk", "scaling", dpi / 72)
        except (AttributeError, OSError):
            pass
    scale = max(1.0, root.winfo_fpixels("1i") / 96)
    families = set(font.families(root))
    family = next((name for name in ("Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC",
                                     "WenQuanYi Micro Hei") if name in families),
                  font.nametofont("TkDefaultFont").actual("family"))
    regular = (family, 10)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=regular, background=CARD, foreground=INK, bordercolor=EDGE,
                    lightcolor=CARD, darkcolor=EDGE, focuscolor=ACCENT)
    root.option_add("*Font", regular)
    style.configure("Page.TFrame", background=BACKGROUND)
    style.configure("Title.TLabel", background=BACKGROUND, font=(family, 17, "bold"))
    style.configure("Save.TLabel", background=BACKGROUND, foreground=MUTED, font=(family, 9))
    style.configure("Heading.TLabel", font=(family, 12, "bold"))
    style.configure("Note.TLabel", font=(family, 9), foreground=MUTED)
    style.configure("Model.TLabel", font=(family, 10, "bold"), foreground=ACCENT)
    style.configure("TButton", padding=(round(9 * scale), round(6 * scale)), anchor="center",
                    width=0, background="#f4f6fc", borderwidth=1, relief="flat")
    style.map("TButton", background=[("disabled", BACKGROUND), ("pressed", EDGE), ("active", TINT)],
              foreground=[("disabled", "#95a0b5"), ("active", ACCENT)])
    style.configure("Action.TButton", background=ACCENT, foreground=CARD, bordercolor=ACCENT,
                    darkcolor=ACCENT, lightcolor=ACCENT)
    style.map("Action.TButton", background=[("disabled", "#a0aee7"), ("pressed", "#2939a2"),
                                             ("active", "#3449be")], foreground=[("!disabled", CARD),
                                                                                ("disabled", CARD)])
    style.configure("TEntry", padding=round(6 * scale), fieldbackground="#fafbfe")
    style.configure("TCombobox", padding=round(5 * scale), arrowsize=round(14 * scale))
    for kind in ("TEntry", "TCombobox"):
        style.map(kind, bordercolor=[("focus", ACCENT)], fieldbackground=[("readonly", "#fafbfe")],
                  foreground=[("readonly", INK)])
    for direction in ("Vertical", "Horizontal"):
        style.configure(f"{direction}.TScrollbar", troughcolor=BACKGROUND, background=EDGE,
                        borderwidth=0, arrowsize=round(12 * scale))
    return scale


class ScrollPanel(ttk.Frame):
    def __init__(self, parent, padding):
        super().__init__(parent, style="Page.TFrame")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=BACKGROUND, highlightthickness=0, width=1, height=1,
                                yscrollincrement=padding)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(self, command=self.canvas.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.canvas.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.canvas.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.content = ttk.Frame(self.canvas, style="Page.TFrame", padding=(padding, 0))
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(1, weight=1)
        self.item = self.canvas.create_window(0, 0, anchor="nw", window=self.content)

        def resize(event):
            width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
            needed = self.content.winfo_reqwidth(), self.content.winfo_reqheight()
            if needed[0] > width:
                horizontal.grid()
            else:
                horizontal.grid_remove()
            wide, tall = max(width, needed[0]), max(height, needed[1])
            self.canvas.itemconfigure(self.item, width=wide, height=tall)
            self.canvas.configure(scrollregion=(0, 0, wide, tall))

        self.resize = resize
        self.canvas.bind("<Configure>", resize)
        self.content.bind("<Configure>", resize)
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.winfo_toplevel().bind(event, self._wheel, add="+")

    def _wheel(self, event):
        if not str(event.widget).startswith(str(self) + "."):
            return
        if isinstance(event.widget, (tk.Listbox, tk.Text, ttk.Combobox)):
            return
        units = -3 if event.num == 4 or event.delta > 0 else 3
        self.canvas.yview_scroll(units, "units")


class SecretField(ttk.Frame):
    def __init__(self, parent, variable, scale, readonly=False):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(self, width=1, show=MASK, textvariable=variable,
                               state="readonly" if readonly else "normal")
        self.entry.grid(row=0, column=0, sticky="ew")
        self.eye = ttk.Button(self, text="显示", compound="left")
        self.eye.grid(row=0, column=1, padx=(4, 0))
        size = round(16 * scale)
        self.icon = tk.PhotoImage(master=self, width=size, height=size)
        for row in range(size):
            for col in range(size):
                across, down = abs(2 * col - size + 1) / size, abs(2 * row - size + 1) / size
                if abs(0.63 * (1 - across ** 2) - down) < 1.5 / size or across ** 2 + down ** 2 < 0.07:
                    self.icon.put(MUTED, (col, row))
        self.eye.configure(image=self.icon)

    def reveal(self, visible):
        self.entry.configure(show="" if visible else MASK)
        self.eye.configure(text="隐藏" if visible else "显示")


def wrapping(parent, **kwargs):
    label = ttk.Label(parent, width=1, wraplength=100, **kwargs)

    def resize(event):
        width = max(40, event.width - 2)
        if label.winfo_pixels(label.cget("wraplength")) != width:
            label.configure(wraplength=width)

    label.bind("<Configure>", resize)
    return label


class Layout:
    def __init__(self, root: tk.Tk, settings: Settings):
        self.root = root
        self.scale = theme(root)
        self.pad = round(12 * self.scale)
        self.gap = round(7 * self.scale)
        root.title(APP_NAME)
        root.configure(bg=BACKGROUND)
        width, height = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(window_geometry(settings.geometry, width, height))
        root.minsize(min(640, width), min(400, height))
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)
        self.name = tk.StringVar(root)
        self.url = tk.StringVar(root)
        self.key = tk.StringVar(root)
        self.search = tk.StringVar(root)
        self.port = tk.StringVar(root, str(settings.port))
        self.local_key = tk.StringVar(root, settings.local_key)
        top = ttk.Frame(root, style="Page.TFrame", padding=(2 * self.pad, self.pad))
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text=APP_NAME, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.saved = ttk.Label(top, style="Save.TLabel")
        self.saved.grid(row=0, column=1, sticky="e")
        self.split = tk.PanedWindow(root, orient="horizontal", bg=EDGE, bd=0, showhandle=False,
                                    sashwidth=self.gap, sashrelief="flat", opaqueresize=True)
        self.split.grid(row=1, column=0, sticky="nsew", padx=self.gap, pady=(0, self.pad))
        self.left, self.right = (ScrollPanel(self.split, self.gap) for _ in range(2))
        for panel in (self.left, self.right):
            self.split.add(panel, minsize=260, stretch="always")
        self._source()
        self._models()
        self._server()
        self._logs()
        root.after_idle(self._place_sash)

    def _place_sash(self):
        self.root.update_idletasks()
        self.split.sash_place(0, int(self.split.winfo_width() * 0.47), 0)

    def _card(self, panel, row):
        card = ttk.Frame(panel.content, padding=self.pad)
        card.grid(row=row, column=0, sticky="nsew", pady=(self.pad if row else 0, 0))
        card.columnconfigure(0, weight=1)
        return card

    def _line(self, parent, row, weight=0):
        line = ttk.Frame(parent)
        line.grid(row=row, column=0, sticky="ew", pady=(self.gap if row else 0, 0))
        line.columnconfigure(weight, weight=1)
        return line

    def _source(self):
        card = self._card(self.left, 0)
        ttk.Label(card, text="上游来源", style="Heading.TLabel").grid(row=0, column=0, sticky="w")
        modes = self._line(card, 1)
        self.modes = {}
        for column, (name, title) in enumerate(MODES.items()):
            modes.columnconfigure(column, weight=1, uniform="mode")
            button = ttk.Button(modes, text=title)
            button.grid(row=0, column=column, sticky="ew")
            self.modes[name] = button
        self.custom = custom = self._line(card, 2)
        selector = self._line(custom, 0)
        self.profiles = ttk.Combobox(selector, state="readonly", width=1)
        self.profiles.grid(row=0, column=0, sticky="ew")
        self.add = ttk.Button(selector, text="＋ 添加")
        self.add.grid(row=0, column=1, padx=self.gap)
        self.delete = ttk.Button(selector, text="删除")
        self.delete.grid(row=0, column=2)
        self.profile_entries = []
        for row, (label, variable) in enumerate((("名称", self.name), ("地址", self.url), ("密钥", self.key)), 1):
            line = self._line(custom, row, 1)
            ttk.Label(line, text=label).grid(row=0, column=0, padx=(0, self.pad))
            if variable is self.key:
                self.custom_key = field = SecretField(line, variable, self.scale)
                self.profile_entries.append(field.entry)
            else:
                field = ttk.Entry(line, textvariable=variable, width=1)
                self.profile_entries.append(field)
            field.grid(row=0, column=1, sticky="ew")
        custom.grid_remove()

    def _models(self):
        card = self._card(self.left, 1)
        card.rowconfigure(3, weight=1)
        heading = self._line(card, 0, 1)
        ttk.Label(heading, text="模型", style="Heading.TLabel").grid(row=0, column=0)
        self.count = ttk.Label(heading, style="Note.TLabel", text="0 个")
        self.count.grid(row=0, column=1, sticky="w", padx=self.gap)
        self.fetch = ttk.Button(heading, text="拉取模型", style="Action.TButton")
        self.fetch.grid(row=0, column=2)
        self.default = wrapping(card, text="未选择默认模型", style="Model.TLabel")
        self.default.grid(row=1, column=0, sticky="ew", pady=(self.gap, 0))
        search = self._line(card, 2, 1)
        ttk.Label(search, text="搜索").grid(row=0, column=0, padx=(0, self.gap))
        ttk.Entry(search, textvariable=self.search, width=1).grid(row=0, column=1, sticky="ew")
        listing = ttk.Frame(card)
        listing.grid(row=3, column=0, sticky="nsew", pady=(self.gap, 0))
        listing.columnconfigure(0, weight=1)
        listing.rowconfigure(0, weight=1)
        self.models = tk.Listbox(listing, bg="#fafbfe", fg=INK, selectbackground=ACCENT,
                                 selectforeground=CARD, activestyle="none", highlightbackground=EDGE,
                                 highlightcolor=ACCENT, highlightthickness=1, borderwidth=0,
                                 exportselection=False, width=1, height=7)
        self.models.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(listing, command=self.models.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(listing, orient="horizontal", command=self.models.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.models.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        ttk.Label(card, text="单击模型即可设为默认", style="Note.TLabel").grid(
            row=4, column=0, sticky="w", pady=(self.gap, 0))

    def _server(self):
        card = self._card(self.right, 0)
        heading = self._line(card, 0)
        ttk.Label(heading, text="本地服务", style="Heading.TLabel").grid(row=0, column=0, sticky="w")
        self.status = ttk.Label(heading, text="●  已停止", style="Note.TLabel")
        self.status.grid(row=0, column=1)
        port_line = self._line(card, 1, 1)
        ttk.Label(port_line, text="监听端口").grid(row=0, column=0)
        self.port_entry = ttk.Entry(port_line, textvariable=self.port, width=6)
        self.port_entry.grid(row=0, column=1, sticky="ew", padx=self.pad)
        self.power = ttk.Button(port_line, text="启动服务", style="Action.TButton")
        self.power.grid(row=0, column=2)
        label = self._line(card, 2)
        ttk.Label(label, text="本地 API 密钥").grid(row=0, column=0, sticky="w")
        self.rotate = ttk.Button(label, text="重新生成")
        self.rotate.grid(row=0, column=1)
        key_line = self._line(card, 3)
        self.local = SecretField(key_line, self.local_key, self.scale, readonly=True)
        self.local.grid(row=0, column=0, sticky="ew")
        self.copy_key = ttk.Button(key_line, text="复制")
        self.copy_key.grid(row=0, column=1, padx=(self.gap, 0))
        self.lan_label = ttk.Label(card, text="局域网访问地址", style="Note.TLabel")
        self.lan_label.grid(row=4, column=0, sticky="w", pady=(self.pad, 0))
        self.addresses = self._line(card, 5)
        actions = self._line(card, 6)
        for column in (0, 1):
            actions.columnconfigure(column, weight=1, uniform="tests")
        self.probe = ttk.Button(actions, text="测试连通性")
        self.probe.grid(row=0, column=0, sticky="ew", padx=(0, self.gap))
        self.chat = ttk.Button(actions, text="测试对话", state="disabled")
        self.chat.grid(row=0, column=1, sticky="ew")
        self.hint = wrapping(card, text="请先选择默认模型，再测试对话", style="Note.TLabel")
        self.hint.grid(row=7, column=0, sticky="ew", pady=(self.gap, 0))

    def _logs(self):
        card = self._card(self.right, 1)
        card.rowconfigure(1, weight=1)
        header = self._line(card, 0)
        ttk.Label(header, text="运行日志", style="Heading.TLabel").grid(row=0, column=0, sticky="w")
        self.clear = ttk.Button(header, text="清空")
        self.clear.grid(row=0, column=1)
        body = ttk.Frame(card)
        body.grid(row=1, column=0, sticky="nsew", pady=(self.gap, 0))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.log = tk.Text(body, wrap="char", state="disabled", width=1, height=5, bd=0,
                           highlightthickness=0, bg="#f6f8fd", fg=INK, padx=self.gap, pady=self.gap,
                           spacing3=3)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, command=self.log.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)


def run() -> None:
    from .controller import Controller

    for logger in ("httpx", "httpcore", "openai"):
        logging.getLogger(logger).setLevel(logging.CRITICAL + 1)
    enable_dpi()
    root = tk.Tk()
    set_window_icon(root)
    try:
        settings = load_config()
    except OSError:
        messagebox.showerror(APP_NAME, "配置读写失败，请检查文件夹权限和磁盘空间。", parent=root)
        root.destroy()
        return
    Controller(Layout(root, settings), settings)
    root.mainloop()
