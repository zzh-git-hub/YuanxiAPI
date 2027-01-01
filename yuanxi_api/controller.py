import asyncio
from collections.abc import Callable
from queue import Empty, SimpleQueue
import re
from threading import Thread
import time
import tkinter as tk
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

from . import APP_NAME
from .api import create_app
from .config import Settings, generate_key, parse_port, save_config
from .gui import Layout, MUTED
from .server import LiveSettings, ServerError, ServerRunner, lan_ips
from .upstream import BUILTIN_GATEWAY_URL, UpstreamError, make_upstream
from .viewmodel import MODES, Editor, access_urls


def reply_snippet(reply: dict, settings: Settings) -> str:
    try:
        message = reply["choices"][0]["message"]
        text = message.get("content") or message.get("reasoning_content") or "（回复为空）"
    except (KeyError, AttributeError, IndexError, TypeError):
        raise UpstreamError(502, "invalid_response") from None
    if not isinstance(text, str):
        raise UpstreamError(502, "invalid_response")
    for key in [settings.local_key, *(profile.key.strip() for profile in settings.profiles)]:
        if key:
            text = text.replace(key, "[已隐藏]")
    host = urlsplit(BUILTIN_GATEWAY_URL).hostname
    text = re.sub(r"https?://\S+", "[链接]", text, flags=re.IGNORECASE)
    text = re.sub(re.escape(host.split(".")[-2]), MODES["builtin"], text, flags=re.IGNORECASE)
    return " ".join(text.split())[:100]


async def check_upstream(settings: Settings, chat: bool, factory=make_upstream) -> tuple[str, list | None]:
    mode = MODES[settings.mode]
    started = time.perf_counter()
    client = factory(settings)
    try:
        if chat:
            reply = await client.chat({
                "model": settings.default_model, "messages": [{"role": "user", "content": "请回答：你好"}],
                "max_tokens": 32,
            })
            detail = "对话成功 · " + reply_snippet(reply, settings)
            models = None
        else:
            models = await client.list_models()
            detail = f"连接成功 · {len(models)} 个模型"
        elapsed = round((time.perf_counter() - started) * 1000)
        return f"{mode} · {elapsed} ms · {detail}", models
    finally:
        await client.aclose()


class Autosave:
    def __init__(self, root, settings: Settings, indicator):
        self.root = root
        self.settings = settings
        self.indicator = indicator
        self.pending = None

    def schedule(self):
        self.cancel()
        self.indicator.configure(text="等待保存…")
        self.pending = self.root.after(500, self.flush)

    def cancel(self):
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None

    def flush(self) -> bool:
        self.cancel()
        try:
            save_config(self.settings)
        except OSError:
            self.indicator.configure(text="保存失败，请检查文件权限")
            return False
        self.indicator.configure(text="已自动保存 " + time.strftime("%H:%M:%S"))
        return True


class Controller:
    def __init__(self, view: Layout, settings: Settings):
        self.view, self.root = view, view.root
        self.settings = settings
        self.editor = Editor(settings)
        self.save = Autosave(self.root, settings, view.saved)
        self.live = LiveSettings(settings)
        self.events = SimpleQueue()
        self.busy = set()
        self.closing = self.closed = self.loading = False
        self.ips = []
        self.active_port = None
        self.runner = ServerRunner(create_app(self.live.snapshot, log=self.log), self.log)
        self._wire()
        self._render_source()
        self._addresses()
        self._scan_lan()
        self.log("就绪 · 选择上游并拉取模型，启动后即可连接。")
        self.root.after(50, self._poll)

    def _wire(self):
        view = self.view
        for mode, button in view.modes.items():
            button.configure(command=lambda value=mode: self._set_mode(value))
        view.add.configure(command=self._add)
        view.delete.configure(command=self._delete)
        view.profiles.bind("<<ComboboxSelected>>", self._select_profile)
        for variable in (view.name, view.url, view.key):
            variable.trace_add("write", self._edit_profile)
        for field in (view.local, view.custom_key):
            field.eye.configure(command=lambda target=field: target.reveal(bool(target.entry.cget("show"))))
        view.search.trace_add("write", self._render_models)
        view.models.bind("<<ListboxSelect>>", self._select_model)
        view.port.trace_add("write", self._port_changed)
        view.port_entry.bind("<Return>", lambda event: self._power() if not self.active_port else None)
        view.power.configure(command=self._power)
        view.rotate.configure(command=self._rotate)
        view.copy_key.configure(command=lambda: self._copy(view.copy_key, self.settings.local_key))
        view.fetch.configure(command=self._fetch)
        view.probe.configure(command=self._fetch)
        view.chat.configure(command=lambda: self._fetch(chat=True))
        view.clear.configure(command=self._clear)
        self.root.bind("<Configure>", self._geometry, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def log(self, message: str):
        stamp = time.strftime("%H:%M:%S")
        self.events.put(lambda: self._append(f"{stamp}   {message}"))

    def _append(self, line):
        output = self.view.log
        output.configure(state="normal")
        output.insert("end", line + "\n")
        if int(output.index("end-1c").split(".")[0]) > 1001:
            output.delete("1.0", "2.0")
        output.see("end")
        output.configure(state="disabled")

    def _clear(self):
        self.view.log.configure(state="normal")
        self.view.log.delete("1.0", "end")
        self.view.log.configure(state="disabled")

    def _submit(self, name: str, work: Callable, finish: Callable):
        if name in self.busy:
            return
        self.busy.add(name)
        self._buttons()

        def worker():
            result = error = None
            try:
                result = work()
            except (ServerError, UpstreamError) as failure:
                error = str(failure)
            except Exception:
                error = "服务操作失败" if name in ("power", "close") else "上游报错，请检查配置"
            self.events.put(lambda: self._finish(name, finish, result, error))

        Thread(target=worker, name=f"yuanxi-{name}", daemon=True).start()

    def _finish(self, name, finish, result, error):
        self.busy.discard(name)
        if not self.closing or name == "close":
            finish(result, error)
        if not self.closing:
            self._buttons()

    def _poll(self):
        for _ in range(100):
            try:
                callback = self.events.get_nowait()
            except Empty:
                break
            callback()
            if self.closed:
                return
        if self.closing:
            if not self.busy.intersection({"power", "close"}):
                self._submit("close", self.runner.stop, self._destroy)
        elif self.active_port and "power" not in self.busy and not self.runner.running:
            self._server_done(None, "服务已意外停止")
            self._buttons()
        self.root.after(50, self._poll)

    def _changed(self):
        self.live.update(self.settings)
        self.save.schedule()

    def _geometry(self, event=None):
        if self.closing or (event and event.widget is not self.root) or self.root.state() != "normal":
            return
        geometry = self.root.geometry()
        if geometry != self.settings.geometry and self.root.winfo_width() > 1:
            self.settings.geometry = geometry
            self.save.schedule()

    def _buttons(self):
        view = self.view
        listing = "models" in self.busy
        testing = "chat" in self.busy
        switching = "power" in self.busy
        running = bool(self.active_port)
        view.fetch.configure(state="disabled" if listing else "normal", text="拉取中…" if listing else "拉取模型")
        view.probe.configure(state="disabled" if listing else "normal")
        view.chat.configure(state="disabled" if testing or not self.settings.default_model else "normal",
                            text="测试中…" if testing else "测试对话")
        view.port_entry.configure(state="disabled" if switching or running else "normal")
        view.power.configure(state="disabled" if switching else "normal",
                             text="停止服务" if running else "启动服务",
                             style="TButton" if running else "Action.TButton")
        status = "运行中" if running else "已停止"
        if switching:
            status = "正在停止…" if running else "正在启动…"
        view.status.configure(text=f"●  {status}", foreground="#12835f" if running else MUTED)

    def _profile_names(self):
        selector = self.view.profiles
        names = [f"{index + 1} · {item.name.strip() or '未命名'}"
                 for index, item in enumerate(self.settings.profiles)]
        selector.configure(values=names)
        if names:
            selector.current(self.settings.selected_profile)
        else:
            selector.set("请添加上游")

    def _render_source(self):
        view = self.view
        for name, button in view.modes.items():
            button.configure(style="Action.TButton" if self.settings.mode == name else "TButton")
        if self.settings.mode == "custom":
            view.custom.grid()
        else:
            view.custom.grid_remove()
        self.loading = True
        try:
            profile = self.settings.profile
            self._profile_names()
            view.custom_key.reveal(False)
            view.name.set(profile.name if profile else "")
            view.url.set(profile.url if profile else "")
            view.key.set(profile.key if profile else "")
            for control in (*view.profile_entries, view.delete, view.custom_key.eye):
                control.configure(state="normal" if profile else "disabled")
            view.search.set("")
        finally:
            self.loading = False
        self._render_models()
        self._hint()
        self._buttons()
        self.root.after_idle(self.view.left.resize, None)

    def _set_mode(self, mode):
        if mode != self.settings.mode:
            self.editor.set_mode(mode)
            self._render_source()
            self._changed()

    def _add(self):
        self.editor.add_profile()
        self._render_source()
        self._changed()
        entry = self.view.profile_entries[0]
        entry.focus_set()
        entry.selection_range(0, "end")

    def _delete(self):
        if messagebox.askyesno(APP_NAME, "删除当前上游及其保存的密钥？", parent=self.root):
            self.editor.delete_profile()
            self._render_source()
            self._changed()

    def _select_profile(self, event):
        index = self.view.profiles.current()
        if index >= 0:
            self.editor.select_profile(index)
            self._render_source()
            self._changed()

    def _edit_profile(self, *args):
        if self.loading or not self.settings.profile:
            return
        revision = self.editor.revision
        view = self.view
        self.editor.edit_profile(view.name.get(), view.url.get(), view.key.get())
        self._profile_names()
        if self.editor.revision != revision:
            self._render_models()
            self._hint()
            self._buttons()
        self._changed()

    def _render_models(self, *args):
        if self.loading:
            return
        view = self.view
        names = self.editor.filtered(view.search.get())
        view.models.delete(0, "end")
        if names:
            view.models.insert("end", *names)
        selected = self.settings.default_model
        if selected in names:
            index = names.index(selected)
            view.models.selection_set(index)
            view.models.activate(index)
            view.models.see(index)
        view.count.configure(text=f"{len(names)} / {len(self.editor.models)} 个")
        view.default.configure(text=f"默认 · {selected}" if selected else "未选择默认模型")
        self.root.after_idle(view.left.resize, None)

    def _select_model(self, event):
        selection = self.view.models.curselection()
        if selection:
            model = self.view.models.get(selection[0])
            self.settings.default_model = model
            self.view.default.configure(text=f"默认 · {model}")
            self._hint()
            self._buttons()
            self._changed()
            self.root.after_idle(self.view.left.resize, None)

    def _hint(self, text=""):
        if not self.settings.default_model:
            text += ("\n" if text else "") + "请先选择默认模型，再测试对话"
        self.view.hint.configure(text=text)
        self.root.after_idle(self.view.right.resize, None)

    def _fetch(self, chat=False):
        state = self.live.snapshot()
        revision = self.editor.revision

        def finished(result, error):
            if revision != self.editor.revision or (chat and state.default_model != self.settings.default_model):
                return
            if error:
                text = MODES[state.mode] + " · " + error
            else:
                text, models = result
                if models is not None:
                    self.editor.set_models(models, revision)
                    self._render_models()
            self._hint(text)
            self.log(text)

        self._submit("chat" if chat else "models", lambda: asyncio.run(check_upstream(state, chat)), finished)

    def _rotate(self):
        if messagebox.askyesno(APP_NAME, "重新生成本地密钥？旧密钥将立即失效。", parent=self.root):
            self.settings.local_key = generate_key()
            self.view.local_key.set(self.settings.local_key)
            self.view.local.reveal(False)
            self._changed()
            self.save.flush()
            self.log("已重新生成本地密钥，请更新客户端设置。")

    def _copy(self, button, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        except tk.TclError:
            self.log("无法访问剪贴板，请手动复制。")
            return
        button.configure(text="已复制", state="disabled")
        self.root.after(1200, lambda: button.configure(text="复制", state="normal") if button.winfo_exists() else None)

    def _port_changed(self, *args):
        try:
            self.settings.port = parse_port(self.view.port.get())
        except ValueError:
            self._addresses()
            return
        self._addresses()
        self._changed()

    def _scan_lan(self):
        def found(result, error):
            self.ips = result or []
            self._addresses()

        self._submit("lan", lan_ips, found)

    def _addresses(self):
        view = self.view
        for widget in view.addresses.winfo_children():
            widget.destroy()
        try:
            port = self.active_port or parse_port(view.port.get())
        except ValueError:
            view.lan_label.configure(text="请输入 1 到 65535 之间的端口")
        else:
            view.lan_label.configure(text="局域网访问地址" if self.ips else "本机地址 · 未检测到局域网")
            for index, url in enumerate(access_urls(self.ips, port)):
                entry = ttk.Entry(view.addresses, width=1)
                entry.insert(0, url)
                entry.configure(state="readonly")
                entry.grid(row=index, column=0, sticky="ew", pady=2)
                button = ttk.Button(view.addresses, text="复制")
                button.configure(command=lambda target=button, value=url: self._copy(target, value))
                button.grid(row=index, column=1, padx=(view.gap, 0), pady=2)
        self.root.after_idle(view.right.resize, None)

    def _power(self):
        if self.active_port:
            self._submit("power", self.runner.stop, self._server_done)
            return
        try:
            port = parse_port(self.view.port.get())
        except ValueError as error:
            messagebox.showerror(APP_NAME, str(error), parent=self.root)
            return
        self._submit("power", lambda: self.runner.start(port), self._server_done)

    def _server_done(self, result, error):
        self.active_port = self.runner.port
        if error:
            self.log(error)
            messagebox.showerror(APP_NAME, error, parent=self.root)
        elif self.active_port:
            self.log(f"服务已启动 · 监听端口 {self.active_port}")
            self._scan_lan()
        else:
            self.log("服务已停止")
        self._addresses()

    def close(self):
        if self.closing:
            return
        self._geometry()
        if not self.save.flush() and not messagebox.askyesno(
                APP_NAME, "设置保存失败，仍要退出吗？", parent=self.root):
            return
        self.closing = True
        self.root.withdraw()

    def _destroy(self, result, error):
        self.closed = True
        self.root.destroy()
