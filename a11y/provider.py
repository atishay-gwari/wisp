# a11y/provider.py — chooses where snapshots come from: agent-desktop first, Windows UIA fallback.
# Used by: main.py, executor/runner.py, executor/observer.py.

# Providers share one interface:
#   snapshot(app_hint) -> a11y.tree.Snapshot      (focused window, element bounds in screen px)
#   act(element, action, text=None) -> dict       (headless action by ref; may raise A11yError)
#   warm() / close()

from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Any, Callable, Optional

import config
from a11y import client as _client_mod
from a11y.client import A11yError
from a11y.tree import Element, Snapshot, from_agent_desktop, from_uia_rows
from wisp_platform import plat

log = logging.getLogger("assistant-cursor")

# Extra UIA control types the provider asks for on top of tools.uia._WANTED.
_UIA_EXTRA_TYPES = {"Document", "Slider", "SplitButton", "Spinner"}

_RETRY_WITH_HINT = ("WINDOW_NOT_FOUND", "AMBIGUOUS_TARGET")


def _proc_stem(name: str) -> str:
    name = os.path.basename(name or "").lower()
    return name[:-4] if name.endswith(".exe") else name


def own_process_names() -> set:
    """Process names that mean 'this is Wisp itself' (python, or the packaged exe)."""
    names = {"python", "pythonw"}
    exe = _proc_stem(sys.executable)
    if exe:
        names.add(exe)
    return names


def is_own_app(app_name: Optional[str]) -> bool:
    return _proc_stem(app_name or "") in own_process_names() and bool(app_name)


class AgentDesktopProvider:
    def __init__(self, client_factory: Callable[[], Any] = _client_mod.make_client):
        self._factory = client_factory
        self._client = None
        self._lock = threading.Lock()
        self._warm_thread: Optional[threading.Thread] = None

    # -- client lifecycle ---------------------------------------------
    def _get_client(self):
        with self._lock:
            if self._client is None:
                self._client = self._factory()
            return self._client

    def _restart_client(self):
        with self._lock:
            old, self._client = self._client, None
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        return self._get_client()

    def warm(self) -> None:
        """Start the agent-desktop server in the background so first use isn't slow."""
        def _run():
            try:
                self._get_client()
            except Exception as e:
                log.warning("agent-desktop warm-up failed: %s", e)
        self._warm_thread = threading.Thread(target=_run, name="a11y-warm", daemon=True)
        self._warm_thread.start()

    # -- snapshot -----------------------------------------------------
    def _timed(self, fn: Callable[[], dict]) -> dict:
        timeout = float(config.A11Y_SNAPSHOT_TIMEOUT_SEC)
        box: dict = {}

        def _run():
            try:
                box["data"] = fn()
            except BaseException as e:      # noqa: BLE001 - re-raised in caller
                box["err"] = e

        t = threading.Thread(target=_run, name="a11y-snapshot", daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            raise A11yError("TIMEOUT", f"snapshot took longer than {timeout}s")
        if "err" in box:
            raise box["err"]
        return box["data"]

    @staticmethod
    def _snap_kwargs() -> dict:
        """Only non-default snapshot options are passed, so default behaviour is unchanged."""
        kw: dict = {}
        if getattr(config, "A11Y_MAX_DEPTH", None) is not None:
            kw["max_depth"] = int(config.A11Y_MAX_DEPTH)
        if not getattr(config, "A11Y_INTERACTIVE_ONLY", True):
            kw["interactive_only"] = False
        if not getattr(config, "A11Y_COMPACT", True):
            kw["compact"] = False
        return kw

    def _snap(self, app: Optional[str]) -> dict:
        kw = self._snap_kwargs()
        try:
            client = self._get_client()
            return self._timed(lambda: client.snapshot(app=app, include_bounds=True, **kw))
        except A11yError as e:
            if e.code != "TRANSPORT_CLOSED":
                raise
        log.warning("agent-desktop transport closed; restarting once")
        client = self._restart_client()
        return self._timed(lambda: client.snapshot(app=app, include_bounds=True, **kw))

    def snapshot(self, app_hint: Optional[str] = None) -> Snapshot:
        try:
            data = self._snap(None)
        except A11yError as e:
            if e.code in _RETRY_WITH_HINT and app_hint:
                data = self._snap(app_hint)
            else:
                raise
        else:
            if app_hint and is_own_app(_app_name(data)):
                data = self._snap(app_hint)
        return from_agent_desktop(data)

    # -- actions ------------------------------------------------------
    def act(self, element: Element, action: str, text: Optional[str] = None) -> dict:
        if not element.ref:
            raise A11yError("NOT_SUPPORTED", "element has no agent-desktop ref")
        return self._get_client().act(element.ref, action, text)

    def close(self) -> None:
        with self._lock:
            c, self._client = self._client, None
        if c is not None:
            try:
                c.close()
            except Exception:
                pass
        try:      # always wipe leftover snapshot refmaps (they hold full element values)
            _client_mod.wipe_snapshots()
        except Exception:      # noqa: BLE001
            pass


def _app_name(data: dict) -> str:
    app = data.get("app")
    if isinstance(app, dict):
        app = app.get("name")
    return app or ""


class UiaProvider:
    """Windows UI Automation reader (Phase 1 fast path). Read-only: it has no refs."""

    def snapshot(self, app_hint: Optional[str] = None) -> Snapshot:
        from tools import uia
        hwnd = uia._focused_hwnd()
        app, title = _window_info(hwnd)
        if is_own_app(app) and app_hint:
            other = _hwnd_for_app(app_hint)
            if other:
                hwnd = other
                app, title = _window_info(hwnd)
        rows = uia._collect(hwnd, set(uia._WANTED) | _UIA_EXTRA_TYPES)
        return from_uia_rows(rows, app, title)

    def act(self, element: Element, action: str, text: Optional[str] = None) -> dict:
        raise A11yError("NOT_SUPPORTED", "UIA fallback cannot act by element")

    def warm(self) -> None:
        pass

    def close(self) -> None:
        pass


def _window_info(hwnd: int):
    try:
        info = plat.window_info(hwnd)
        return info.process_name, info.title
    except Exception:
        return "", ""


def _hwnd_for_app(app_hint: str) -> int:
    """First visible titled top-level window whose process name matches the hint."""
    try:
        want = _proc_stem(app_hint)
        for h in plat.list_windows():
            if _proc_stem(_window_info(h)[0]) == want:
                return h
        return 0
    except Exception:
        return 0


class FallbackProvider:
    def __init__(self, primary, secondary=None):
        self.primary = primary
        self.secondary = secondary
        self.last_source: Optional[str] = None

    def snapshot(self, app_hint: Optional[str] = None) -> Snapshot:
        try:
            snap = self.primary.snapshot(app_hint)
        except Exception as e:      # A11yError or anything unexpected from the transport
            if self.secondary is None:
                raise
            log.warning("primary a11y provider failed (%s); using UIA fallback", e)
            snap = self.secondary.snapshot(app_hint)
        self.last_source = snap.source
        return snap

    def act(self, element: Element, action: str, text: Optional[str] = None) -> dict:
        # Elements from a UIA snapshot have no ref; those belong to the secondary provider.
        target = self.primary if element.ref else (self.secondary or self.primary)
        return target.act(element, action, text)

    def warm(self) -> None:
        self.primary.warm()

    def close(self) -> None:
        for p in (self.primary, self.secondary):
            if p is not None:
                p.close()


_provider = None
_provider_lock = threading.Lock()


def get_provider():
    global _provider
    with _provider_lock:
        if _provider is None:
            backend = (config.A11Y_BACKEND or "agent_desktop").lower()
            if backend == "off":
                return None
            if backend == "uia":
                _provider = UiaProvider()
            elif backend == "agent_desktop":
                _provider = FallbackProvider(
                    AgentDesktopProvider(),
                    UiaProvider() if sys.platform == "win32" else None)
            else:
                raise ValueError(f"unknown A11Y_BACKEND {backend!r}")
        return _provider


def reset_provider() -> None:
    global _provider
    with _provider_lock:
        p, _provider = _provider, None
    if p is not None:
        p.close()
