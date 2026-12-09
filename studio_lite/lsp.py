"""Optional Kotlin language server (off by default: it costs about 1 GB of RAM).

Speaks the Language Server Protocol over stdio, so it works with JetBrains' kotlin-lsp
(https://github.com/Kotlin/kotlin-lsp, command: kotlin-lsp --stdio) or fwcd/kotlin-language-server.
Gives red underlines for errors (message in the status bar) and smarter completion.
"""

import json
import os
import pathlib
import shlex
import subprocess
import threading

from .config import IS_WIN, NO_WINDOW
from .util import file_uri_to_path, kill_process_tree, norm_path

LSP_EXTS = (".kt", ".kts")
CHANGE_DELAY_MS = 600


def split_command(command):
    if IS_WIN:
        return [p[1:-1] if len(p) > 1 and p[0] == p[-1] == '"' else p for p in shlex.split(command, posix=False)]
    return shlex.split(command)


def path_to_uri(path):
    return pathlib.Path(os.path.abspath(path)).as_uri()


class LspClient:
    def __init__(self, ide, command, root):
        self.ide, self.command, self.root = ide, command, root
        self.proc = None
        self.ready = False
        self.next_id = 1
        self.pending = {}          # request id -> callback(result)
        self.versions = {}         # uri -> version
        self.change_jobs = {}      # tab -> after id
        self.write_lock = threading.Lock()

    # ----- lifecycle -----
    def start(self):
        args = split_command(self.command)
        if not args:
            raise OSError("empty language server command")
        kw = {"creationflags": NO_WINDOW} if IS_WIN else {"start_new_session": True}
        self.proc = subprocess.Popen(args, cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, **kw)
        threading.Thread(target=self._reader, daemon=True).start()
        root_uri = path_to_uri(self.root)
        self.request("initialize", {
            "processId": os.getpid(), "rootUri": root_uri, "rootPath": self.root,
            "workspaceFolders": [{"uri": root_uri, "name": os.path.basename(self.root)}],
            "capabilities": {"textDocument": {
                "synchronization": {"didSave": True, "dynamicRegistration": False},
                "completion": {"completionItem": {"snippetSupport": False}},
                "publishDiagnostics": {"relatedInformation": False}},
                "workspace": {"workspaceFolders": True, "configuration": True}},
        }, self._on_initialized)

    def _on_initialized(self, result):
        self.notify("initialized", {})
        self.ready = True
        for tab in list(self.ide.tabs.values()):
            self.did_open(tab)
        self.ide.notify("Kotlin language server ready.", "t_ok")

    def stop(self):
        proc, self.proc = self.proc, None
        self.ready = False
        if proc is None or proc.poll() is not None:
            return
        try:
            self._send({"jsonrpc": "2.0", "id": self.next_id, "method": "shutdown", "params": None}, proc)
            self._send({"jsonrpc": "2.0", "method": "exit", "params": None}, proc)
        except OSError:
            pass
        # then make sure it's gone, including the java it runs (on Windows the launcher is a .bat)
        timer = threading.Timer(2.0, kill_process_tree, args=(proc,))
        timer.daemon = True
        timer.start()

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    # ----- JSON-RPC -----
    def _send(self, msg, proc=None):
        proc = proc or self.proc
        if proc is None or proc.stdin is None:
            return
        data = json.dumps(msg).encode("utf-8")
        with self.write_lock:
            proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
            proc.stdin.flush()

    def request(self, method, params, callback=None):
        rid = self.next_id
        self.next_id += 1
        if callback:
            self.pending[rid] = callback
        try:
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        except OSError:
            self._died()

    def notify(self, method, params):
        try:
            self._send({"jsonrpc": "2.0", "method": method, "params": params})
        except OSError:
            self._died()

    def _reader(self):
        out = self.proc.stdout
        while True:
            length = None
            while True:
                line = out.readline()
                if not line:
                    self.ide.call_ui(self._died)
                    return
                line = line.strip()
                if not line:
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1])
            if length is None:
                continue
            try:
                msg = json.loads(out.read(length).decode("utf-8", "replace"))
            except ValueError:
                continue
            self.ide.call_ui(self._dispatch, msg)

    def _dispatch(self, msg):
        if "id" in msg and "method" in msg:                  # request from the server: answer politely
            method = msg["method"]
            result = None
            if method == "workspace/configuration":
                result = [None] * len((msg.get("params") or {}).get("items", []))
            self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        elif "id" in msg:                                    # response to our request
            cb = self.pending.pop(msg["id"], None)
            if cb and "error" not in msg:
                cb(msg.get("result"))
        elif msg.get("method") == "textDocument/publishDiagnostics":
            params = msg.get("params") or {}
            self._apply_diagnostics(params.get("uri", ""), params.get("diagnostics") or [])

    def _died(self):
        if self.ready or self.proc is not None:
            self.ready = False
            self.ide.notify("Kotlin language server stopped. (Settings > language server)", "t_warn")

    # ----- documents -----
    def handles(self, tab):
        return self.ready and tab.path.lower().endswith(LSP_EXTS)

    def did_open(self, tab):
        if not self.handles(tab):
            return
        uri = path_to_uri(tab.path)
        self.versions[uri] = 1
        self.notify("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "kotlin", "version": 1, "text": tab.text.get("1.0", "end-1c")}})

    def did_close(self, tab):
        if self.handles(tab):
            self.notify("textDocument/didClose", {"textDocument": {"uri": path_to_uri(tab.path)}})

    def did_save(self, tab):
        if self.handles(tab):
            self.flush_change(tab)
            self.notify("textDocument/didSave", {"textDocument": {"uri": path_to_uri(tab.path)}})

    def schedule_change(self, tab):
        job = self.change_jobs.pop(tab, None)
        if job is not None:
            self.ide.after_cancel(job)
        self.change_jobs[tab] = self.ide.after(CHANGE_DELAY_MS, lambda: self.flush_change(tab))

    def flush_change(self, tab):
        job = self.change_jobs.pop(tab, None)
        if job is not None:
            self.ide.after_cancel(job)
        if not self.handles(tab) or not tab.winfo_exists():
            return
        uri = path_to_uri(tab.path)
        self.versions[uri] = self.versions.get(uri, 1) + 1
        self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": self.versions[uri]},
                                               "contentChanges": [{"text": tab.text.get("1.0", "end-1c")}]})

    def complete(self, tab, line, col, callback):
        self.flush_change(tab)

        def done(result):
            items = result.get("items", []) if isinstance(result, dict) else (result or [])
            labels = []
            for it in items:
                label = (it.get("insertText") or it.get("label") or "").split("(")[0].strip()
                if label and label not in labels:
                    labels.append(label)
            callback(labels)
        self.request("textDocument/completion", {"textDocument": {"uri": path_to_uri(tab.path)},
                                                 "position": {"line": line, "character": col}}, done)

    def _apply_diagnostics(self, uri, diagnostics):
        key = norm_path(file_uri_to_path(uri))
        tab = self.ide.tabs.get(key)
        if tab is not None:
            tab.set_diagnostics(diagnostics)


class LspMixin:
    lsp = None

    def start_lsp(self):
        self.stop_lsp()
        if not (self.settings.get("lsp_enabled") and self.project_path):
            return
        client = LspClient(self, self.settings.get("lsp_command") or "kotlin-lsp --stdio", self.project_path)
        try:
            client.start()
        except OSError as e:
            self.notify("Could not start the language server (%s). Check the command in Settings." % e, "t_error")
            return
        self.lsp = client
        self.notify("Starting Kotlin language server...")

    def stop_lsp(self):
        if self.lsp is not None:
            self.lsp.stop()
            for tab in self.tabs.values():
                tab.set_diagnostics([])
        self.lsp = None
