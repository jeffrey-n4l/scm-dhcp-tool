#!/usr/bin/env python3
"""Desktop GUI for strata_dhcp.py.

The GUI does not re-implement the automation. It runs strata_dhcp.py unchanged
inside a pseudo-terminal (macOS/Linux) or through pipes (Windows), so every
safety check, pause and prompt behaves exactly as it does in a terminal.
Prompts are shown as buttons in the window.
"""
from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
if not IS_WIN:
    import pty
    import termios

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "strata_dhcp.py"
LOGS = HERE.parent / "logs"
SETTINGS = Path.home() / ".strata_dhcp_gui.json"
SANS = "Helvetica" if IS_MAC else ("Segoe UI" if IS_WIN else "DejaVu Sans")
MONO = ("Menlo", 11) if IS_MAC else (("Consolas", 10) if IS_WIN else ("DejaVu Sans Mono", 10))


def open_path(path: Path) -> None:
    """Open a file or folder with the system's default app."""
    if IS_WIN:
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.run(["open" if IS_MAC else "xdg-open", str(path)])

sys.path.insert(0, str(HERE))
from strata_dhcp import app_data_dir, format_duration, is_new_server_url, read_csv, validate_editor_url  # noqa: E402

PROGRESS = re.compile(r"^(Check|Added|Verified) (\d+)/(\d+)")
PHASES = {"Check": "Checking existing entries", "Added": "Adding reservations",
          "Verified": "Verifying saved entries"}


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    try:
        SETTINGS.write_text(json.dumps(data, indent=2))
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Strata DHCP Reservations")
        self.geometry("980x780")
        self.minsize(820, 640)

        self.settings = load_settings()
        self.proc: subprocess.Popen | None = None
        self.master_fd: int | None = None
        self.stop_file: str | None = None
        self.out_queue: queue.Queue = queue.Queue()
        self.partial = ""          # current unfinished output line
        self.partial_tick = 0
        self.records = []

        self.csv_var = tk.StringVar(value=self.settings.get("csv", ""))
        self.url_var = tk.StringVar(value=self.settings.get("url", ""))
        self.autosave_var = tk.BooleanVar(value=False)
        self.skipcheck_var = tk.BooleanVar(value=bool(self.settings.get("skip_existing_check", True)))
        self.timeout_var = tk.StringVar(value="20")
        self.settle_var = tk.StringVar(value="2.5")
        self.pause_var = tk.StringVar(value="1")
        self.timer_var = tk.StringVar()
        self.started_at: float | None = None
        self.add_var = tk.StringVar()
        self.cdp_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Choose a CSV and paste the school's DHCP URL.")
        self.phase_var = tk.StringVar()

        self._build()
        self.csv_var.trace_add("write", lambda *_: self.load_csv())
        self.url_var.trace_add("write", lambda *_: self.check_url())
        self.load_csv()
        self.check_url()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self.poll_output)

    # ------------------------------------------------------------------ layout
    def _build(self):
        pad = {"padx": 10, "pady": 4}
        root = ttk.Frame(self, padding=10)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)

        # 1. CSV
        f1 = ttk.LabelFrame(root, text="1. Reservations CSV  (IPAddress, MacAddress, Description)", padding=8)
        f1.grid(row=0, column=0, sticky="nsew", **pad)
        f1.columnconfigure(0, weight=1)
        ttk.Entry(f1, textvariable=self.csv_var).grid(row=0, column=0, sticky="ew")
        ttk.Button(f1, text="Browse…", command=self.pick_csv).grid(row=0, column=1, padx=(6, 0))
        ttk.Button(f1, text="Reload", command=self.load_csv).grid(row=0, column=2, padx=(6, 0))
        self.csv_msg = ttk.Label(f1, text="")
        self.csv_msg.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 2))
        tv_frame = ttk.Frame(f1)
        tv_frame.grid(row=2, column=0, columnspan=3, sticky="nsew")
        tv_frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(tv_frame, columns=("ip", "mac", "desc"), show="headings", height=6)
        for col, label, width in (("ip", "IP Address", 140), ("mac", "MAC Address", 170),
                                  ("desc", "Description", 400)):
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, anchor="w", stretch=(col == "desc"))
        sb = ttk.Scrollbar(tv_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        # 2. URL
        f2 = ttk.LabelFrame(root, text="2. School DHCP server URL  (existing server editor, or Add DHCP Server …/@add)", padding=8)
        f2.grid(row=1, column=0, sticky="ew", **pad)
        f2.columnconfigure(0, weight=1)
        self.url_box = ttk.Combobox(f2, textvariable=self.url_var,
                                    values=self.settings.get("url_history", []))
        self.url_box.grid(row=0, column=0, sticky="ew")
        ttk.Button(f2, text="Paste", command=self.paste_url).grid(row=0, column=1, padx=(6, 0))
        self.url_msg = ttk.Label(f2, text="")
        self.url_msg.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 3. Options
        f3 = ttk.LabelFrame(root, text="3. Run", padding=8)
        f3.grid(row=2, column=0, sticky="ew", **pad)
        self.skipcheck_chk = ttk.Checkbutton(
            f3, variable=self.skipcheck_var,
            text="Skip checking existing entries (much faster; duplicates of existing entries are not caught)")
        self.skipcheck_chk.grid(row=0, column=0, columnspan=2, sticky="w")
        self.adv_btn = ttk.Button(f3, text="Advanced ▸", command=self.toggle_advanced)
        self.adv_btn.grid(row=0, column=2, sticky="e", padx=(16, 0))
        f3.columnconfigure(1, weight=1)

        self.adv = ttk.Frame(f3, padding=(0, 8, 0, 0))
        r = 0
        self.autosave_chk = ttk.Checkbutton(
            self.adv, variable=self.autosave_var,
            text="Existing server: save automatically without asking (--save)")
        self.autosave_chk.grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        for label, var in (("Timeout (seconds)", self.timeout_var),
                           ("Search wait (seconds)", self.settle_var),
                           ("Pause after each cell (seconds)", self.pause_var),
                           ("Add button selector", self.add_var),
                           ("Attach to Chrome (CDP URL)", self.cdp_var)):
            ttk.Label(self.adv, text=label).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Entry(self.adv, textvariable=var, width=40).grid(row=r, column=1, sticky="w", padx=6)
            r += 1

        bar = ttk.Frame(f3)
        bar.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.run_btn = ttk.Button(bar, text="▶  Start", command=self.start)
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="■  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Run logs", command=self.open_logs).pack(side="right", padx=(6, 0))
        ttk.Button(bar, text="Copy log", command=self.copy_log).pack(side="right", padx=6)

        # Prompt panel (hidden until the script asks something)
        self.prompt_frame = tk.Frame(root, bg="#fff4cc", highlightbackground="#e0b400",
                                     highlightthickness=2, padx=10, pady=8)
        self.prompt_label = tk.Label(self.prompt_frame, bg="#fff4cc", fg="#3a2c00", justify="left",
                                     anchor="w", font=(SANS, 14 if IS_MAC else 11, "bold"), wraplength=880)
        self.prompt_label.pack(fill="x")
        self.prompt_buttons = tk.Frame(self.prompt_frame, bg="#fff4cc")
        self.prompt_buttons.pack(fill="x", pady=(8, 0))

        # Status + progress
        f4 = ttk.Frame(root)
        f4.grid(row=4, column=0, sticky="ew", **pad)
        f4.columnconfigure(1, weight=1)
        ttk.Label(f4, textvariable=self.phase_var, width=26).grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(f4, mode="determinate")
        self.progress.grid(row=0, column=1, sticky="ew")
        ttk.Label(f4, textvariable=self.timer_var, width=16, anchor="e",
                  font=(MONO[0], MONO[1] + 1, "bold")).grid(row=0, column=2, sticky="e", padx=(10, 0))
        self.status_lbl = tk.Label(f4, textvariable=self.status_var, anchor="w",
                                   font=(SANS, 13 if IS_MAC else 10, "bold"))
        self.status_lbl.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        # Log
        f5 = ttk.LabelFrame(root, text="Log", padding=4)
        f5.grid(row=5, column=0, sticky="nsew", **pad)
        root.rowconfigure(5, weight=1)
        f5.columnconfigure(0, weight=1)
        f5.rowconfigure(0, weight=1)
        self.log = tk.Text(f5, height=12, wrap="word", font=MONO, state="disabled")
        lsb = ttk.Scrollbar(f5, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=lsb.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        lsb.grid(row=0, column=1, sticky="ns")
        for tag, color in (("error", "#c62828"), ("ok", "#2e7d32"), ("warn", "#b26a00"),
                           ("info", "#1565c0"), ("dim", "#777777")):
            self.log.tag_configure(tag, foreground=color)
        self.log.tag_configure("ok", font=(*MONO, "bold"))

    def toggle_advanced(self):
        if self.adv.winfo_ismapped():
            self.adv.grid_forget()
            self.adv_btn.configure(text="Advanced ▸")
        else:
            self.adv.grid(row=2, column=0, columnspan=3, sticky="ew")
            self.adv_btn.configure(text="Advanced ▾")

    # ------------------------------------------------------------- validation
    def pick_csv(self):
        start = Path(self.csv_var.get()).expanduser().parent if self.csv_var.get() else Path.home() / "Downloads"
        path = filedialog.askopenfilename(title="Choose reservations CSV", initialdir=str(start),
                                          filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if path:
            self.csv_var.set(path)

    def load_csv(self):
        self.tree.delete(*self.tree.get_children())
        self.records = []
        raw = self.csv_var.get().strip()
        if not raw:
            self.csv_msg.configure(text="No CSV selected.", foreground="#777")
            return self.refresh_buttons()
        path = Path(raw).expanduser()
        try:
            self.records = read_csv(path)
        except FileNotFoundError:
            self.csv_msg.configure(text=f"File not found: {path}", foreground="#c62828")
        except Exception as exc:
            self.csv_msg.configure(text=f"✖ {exc}", foreground="#c62828")
        else:
            for rec in self.records:
                self.tree.insert("", "end", values=(rec.ip, rec.mac, rec.description))
            self.csv_msg.configure(
                text=f"✔ {len(self.records)} unique reservations validated (MACs normalized to colons).",
                foreground="#2e7d32")
        self.refresh_buttons()

    def paste_url(self):
        try:
            self.url_var.set(self.clipboard_get().strip())
        except tk.TclError:
            pass

    def url_ok(self) -> bool:
        try:
            validate_editor_url(self.url_var.get())
            return True
        except ValueError:
            return False

    def check_url(self):
        url = self.url_var.get().strip()
        if not url:
            self.url_msg.configure(text="Paste the URL from Strata (see README step 4).", foreground="#777")
        elif not self.url_ok():
            self.url_msg.configure(text="✖ Not a complete Strata DHCP server URL with ?container=…&containerType=…",
                                   foreground="#c62828")
        elif is_new_server_url(url):
            self.url_msg.configure(
                text="✔ NEW server (Add DHCP Server). You will choose the interface and click Save in Chrome yourself.",
                foreground="#b26a00")
        else:
            name = url.split("/dhcpServer/")[-1].split("?")[0]
            from urllib.parse import unquote
            self.url_msg.configure(text=f"✔ Existing server: {unquote(name)}", foreground="#2e7d32")
        self.refresh_buttons()

    def refresh_buttons(self):
        running = self.proc is not None
        new_server = self.url_ok() and is_new_server_url(self.url_var.get())
        self.autosave_chk.configure(state="disabled" if new_server or running else "normal")
        if new_server:
            self.autosave_var.set(False)
        self.skipcheck_chk.configure(state="disabled" if running else "normal")
        ready = bool(self.records) and self.url_ok() and not running
        self.run_btn.configure(state="normal" if ready else "disabled")
        self.stop_btn.configure(state="normal" if running else "disabled")

    # -------------------------------------------------------------------- run
    def build_args(self) -> list[str]:
        args = [sys.executable, "-u", str(SCRIPT), str(Path(self.csv_var.get()).expanduser()),
                "--url", self.url_var.get().strip()]
        if self.autosave_var.get():
            args.append("--save")
        if self.skipcheck_var.get():
            args.append("--skip-check")
        for flag, var, label in (("--timeout", self.timeout_var, "Timeout"),
                                 ("--settle", self.settle_var, "Search wait"),
                                 ("--edit-pause", self.pause_var, "Pause after each cell")):
            value = var.get().strip()
            try:
                seconds = float(value)
            except ValueError:
                raise ValueError(f"{label} must be a number of seconds, e.g. 2.5") from None
            if seconds < 0 or (flag == "--timeout" and seconds == 0):
                raise ValueError(f"{label} must be more than 0 seconds" if flag == "--timeout"
                                 else f"{label} cannot be negative")
            args += [flag, value]
        for flag, var in (("--add-selector", self.add_var), ("--cdp", self.cdp_var)):
            if var.get().strip():
                args += [flag, var.get().strip()]
        return args

    def start(self):
        try:
            args = self.build_args()
        except ValueError as exc:
            return messagebox.showerror("Invalid option", str(exc))
        if self.autosave_var.get():
            if not messagebox.askyesno("Auto-save", "Save in Strata automatically after entering rows, "
                                       "without asking first?\n\n(Push Config is never performed.)"):
                return
        self.remember()
        self.clear_log()
        self.append(f"$ {' '.join(a if ' ' not in a else repr(a) for a in args[1:])}\n", "dim")
        self.set_status("Starting… a separate Chrome window will open.", "#1565c0")
        self.progress.configure(value=0, maximum=1)
        self.phase_var.set("")

        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        if IS_WIN:
            # No pseudo-terminals on Windows: use pipes, tell the script it is still
            # interactive, and stop it through a file instead of SIGINT.
            # Kept out of %TEMP% (inside AppData), which Store Python may redirect.
            folder = app_data_dir()
            folder.mkdir(parents=True, exist_ok=True)
            fd, self.stop_file = tempfile.mkstemp(prefix="stop_", dir=str(folder))
            os.close(fd)
            os.remove(self.stop_file)
            env.update(STRATA_DHCP_GUI="1", STRATA_DHCP_STOP_FILE=self.stop_file)
            try:
                self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, cwd=str(HERE), env=env,
                                             creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception as exc:
                return messagebox.showerror("Could not start", str(exc))
            read_fd = self.proc.stdout.fileno()
        else:
            master, slave = pty.openpty()
            attrs = termios.tcgetattr(slave)
            attrs[3] &= ~termios.ECHO          # do not echo what the GUI types
            termios.tcsetattr(slave, termios.TCSANOW, attrs)
            try:
                self.proc = subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave, cwd=str(HERE),
                                             env=env, close_fds=True)
            except Exception as exc:
                os.close(master); os.close(slave)
                return messagebox.showerror("Could not start", str(exc))
            os.close(slave)
            self.master_fd = read_fd = master
        self.partial = ""
        threading.Thread(target=self.reader, args=(read_fd, self.proc), daemon=True).start()
        self.started_at = time.monotonic()
        self.tick_timer()
        self.refresh_buttons()

    def tick_timer(self):
        """Update the running clock once a second while the script runs."""
        if self.started_at is None or self.proc is None:
            return
        self.timer_var.set(f"Running {format_duration(time.monotonic() - self.started_at)}")
        self.after(1000, self.tick_timer)

    def reader(self, fd: int, proc: subprocess.Popen):
        while True:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            self.out_queue.put(("data", data.decode("utf-8", "replace")))
        code = proc.wait()
        self.out_queue.put(("exit", code))

    def write_stdin(self, text: str):
        try:
            if IS_WIN:
                if self.proc and self.proc.stdin:
                    self.proc.stdin.write((text + "\n").encode("utf-8"))
                    self.proc.stdin.flush()
            elif self.master_fd is not None:
                os.write(self.master_fd, (text + "\n").encode())
        except (OSError, ValueError):
            pass

    def send(self, text: str):
        self.write_stdin(text)
        self.hide_prompt()
        if self.partial:                      # finish the prompt line in the log
            self.append(self.partial + "\n", "warn")
            self.partial = ""
        self.append(f"> {text or '(Enter)'}\n", "dim")

    def stop(self):
        if not self.proc:
            return
        if not messagebox.askyesno("Stop", "Stop the script now?\n\nIf rows were already entered they stay "
                                   "UNSAVED in Chrome and the script will wait so you can inspect them."):
            return
        if IS_WIN:
            # The script turns this file into Ctrl+C for its main thread only,
            # so Chrome stays open with any partial edits.
            Path(self.stop_file).touch()
            if self.partial.rstrip().endswith(":"):
                # Windows cannot interrupt a blocked input(); an empty answer
                # wakes it and the pending stop fires before anything else runs.
                self.hide_prompt()
                self.partial = ""
                self.write_stdin("")
        else:
            self.proc.send_signal(signal.SIGINT)
        self.set_status("Stopping…", "#b26a00")

    # ------------------------------------------------------------ output pump
    def poll_output(self):
        try:
            while True:
                kind, payload = self.out_queue.get_nowait()
                if kind == "data":
                    self.handle_data(payload)
                else:
                    self.finished(payload)
        except queue.Empty:
            pass
        # A partial line that stays put and ends with ": " is an input() prompt.
        if self.partial and self.proc:
            self.partial_tick += 1
            if self.partial_tick == 4 and self.partial.rstrip().endswith(":"):
                self.show_prompt(self.partial.strip())
        self.after(60, self.poll_output)

    def handle_data(self, text: str):
        text = text.replace("\r\n", "\n").replace("\r", "")
        self.partial_tick = 0
        buf = self.partial + text
        *lines, self.partial = buf.split("\n")
        for line in lines:
            self.handle_line(line)

    def handle_line(self, line: str):
        tag = None
        if line.startswith(("ERROR", "CONFLICT", "Traceback")) or "Stopped without" in line:
            tag = "error"
        elif line.startswith("SUCCESS"):
            tag = "ok"
            self.set_status(line, "#2e7d32")
        elif "UNSAVED" in line:
            tag = "warn"
            self.set_status(line, "#b26a00")
        elif line.startswith(("Plan:", "Validated", "Target:", "No changes", "Run log:",
                              "All ", "Showing ", "Skipping ", "Searching ")):
            tag = "info"
            if line.startswith(("Plan:", "No changes")):
                self.set_status(line, "#1565c0")
        m = PROGRESS.match(line)
        if m:
            self.phase_var.set(PHASES[m[1]])
            self.progress.configure(maximum=int(m[3]), value=int(m[2]))
            self.set_status(f"{PHASES[m[1]]}: {m[2]} of {m[3]}", "#1565c0")
        if line.startswith("ERROR"):
            self.set_status(line, "#c62828")
        self.append(line + "\n", tag)

    def finished(self, code: int):
        if self.partial:
            self.handle_line(self.partial)
            self.partial = ""
        self.hide_prompt()
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
        self.master_fd = None
        if self.stop_file:
            try:
                os.remove(self.stop_file)
            except OSError:
                pass
            self.stop_file = None
        self.proc = None
        took = format_duration(time.monotonic() - self.started_at) if self.started_at else "?"
        self.started_at = None
        self.timer_var.set(f"Took {took}")
        self.append(f"\n[finished with exit code {code} after {took}]\n", "dim")
        if code != 0:
            if not self.status_var.get().startswith("ERROR"):
                self.set_status("Stopped with an error — see the log and the Chrome window.", "#c62828")
        elif not self.status_var.get().startswith(("SUCCESS", "Entries", "No changes", "Plan")):
            self.set_status("Finished.", "#2e7d32")
        self.refresh_buttons()

    # ---------------------------------------------------------------- prompts
    def show_prompt(self, text: str):
        for child in self.prompt_buttons.winfo_children():
            child.destroy()
        friendly, buttons = self.describe_prompt(text)
        self.prompt_label.configure(text=friendly)
        for label, action, primary in buttons:
            b = ttk.Button(self.prompt_buttons, text=label, command=action)
            b.pack(side="left", padx=(0, 8))
            if primary:
                b.focus_set()
        self.prompt_frame.grid(row=3, column=0, sticky="ew", padx=10, pady=6)
        self.set_status("Waiting for you — see the yellow box.", "#b26a00")
        self.bell()
        self.lift()

    def describe_prompt(self, text: str):
        lower = text.lower()
        if "type save" in lower:
            def do_save():
                if messagebox.askyesno("Save in Strata", "Save this DHCP server in Strata now?\n\n"
                                       "The script will reopen it and verify the reservations.\n"
                                       "Push Config is NOT performed."):
                    self.send("SAVE")
            return ("All entered rows were checked. Save the DHCP server in Strata?  (No Push Config.)",
                    [("Save in Strata", do_save, True),
                     ("Don't save — I'll handle it in Chrome", lambda: self.send(""), False)])
        if "reserved lists is visible" in lower:
            return ("In the Chrome window: sign in / complete MFA if asked, and wait until “Reserved Lists” "
                    "is visible and no cell is being edited. Then click Continue.",
                    [("Continue", lambda: self.send(""), True)])
        if "complete interface name" in lower:
            return ("Reservations are entered but the NEW server is UNSAVED.\nIn Chrome: choose the Interface "
                    "Name and other settings, click Save, then reopen the new server's editor. "
                    "Click Continue only after reopening it.",
                    [("I've saved and reopened it — Continue", lambda: self.send(""), True)])
        if "safe to close" in lower:
            return ("Chrome is still open with UNSAVED or partial edits.\nSave or discard them manually in "
                    "Chrome. Click below only when it is safe to close the browser.",
                    [("Safe to close browser", lambda: self.send(""), True)])
        # Unknown prompt: free-text answer.
        entry = ttk.Entry(self.prompt_buttons, width=60)
        entry.pack(side="left", padx=(0, 8))
        entry.bind("<Return>", lambda _e: self.send(entry.get()))
        return (text, [("Send", lambda: self.send(entry.get()), False)])

    def hide_prompt(self):
        self.prompt_frame.grid_forget()

    # ---------------------------------------------------------------- helpers
    def append(self, text: str, tag: str | None = None):
        self.log.configure(state="normal")
        self.log.insert("end", text, tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def copy_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.log.get("1.0", "end"))

    def set_status(self, text: str, color: str):
        self.status_var.set(text)
        self.status_lbl.configure(fg=color)

    def open_logs(self):
        LOGS.mkdir(exist_ok=True)
        open_path(LOGS)

    def remember(self):
        url = self.url_var.get().strip()
        history = [u for u in self.settings.get("url_history", []) if u != url]
        history.insert(0, url)
        self.settings.update(csv=self.csv_var.get(), url=url, url_history=history[:15],
                             skip_existing_check=self.skipcheck_var.get())
        self.url_box.configure(values=self.settings["url_history"])
        save_settings(self.settings)

    def on_close(self):
        if self.proc:
            if not messagebox.askyesno("Quit", "The script is still running. Quit anyway?\n\n"
                                       "Any unsaved rows in Chrome will be lost."):
                return
            self.proc.terminate()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
