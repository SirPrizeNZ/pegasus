from __future__ import annotations

import argparse
import asyncio
import ctypes
import fcntl
import hashlib
import importlib.metadata
import json
import os
import re
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, TextIO

try:
    import nodriver as uc
    from nodriver import cdp
    NODRIVER_IMPORT_ERROR = None
except ModuleNotFoundError as exc:
    uc = None
    cdp = None
    NODRIVER_IMPORT_ERROR = str(exc)
try:
    from automation.commands import AutomationCommand, result
    from automation.clipboard import read_clipboard
except ModuleNotFoundError:
    from commands import AutomationCommand, result
    from clipboard import read_clipboard


LOG_DIR = Path(tempfile.gettempdir()) / "Pegasus" / "Logs"
LOG_FILE = LOG_DIR / "automation.log"
MAX_LOG_BYTES = 2 * 1024 * 1024
WORKER_LIFETIME_LOCK = (
    Path(tempfile.gettempdir()) / "pegasus_persistent_worker.lock"
)

def log(msg: str):
    """Write diagnostics to a bounded temp log without corrupting JSON stdout."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size >= MAX_LOG_BYTES:
            rotated = LOG_FILE.with_suffix(".log.1")
            rotated.unlink(missing_ok=True)
            LOG_FILE.replace(rotated)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as handle:
            handle.write(f"{timestamp} pid={os.getpid()} {msg}\n")
    except Exception:
        pass

class FileLock:
    def __init__(self, name: str = "nodriver_tab_lock", timeout: float = 60.0):
        self.lock_file = Path(tempfile.gettempdir()) / f"{name}.lock"
        self.timeout = timeout
        self.fd = None

    async def __aenter__(self) -> "FileLock":
        self.fd = os.open(self.lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        start_time = time.monotonic()
        while time.monotonic() - start_time < self.timeout:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.ftruncate(self.fd, 0)
                os.write(self.fd, f"{os.getpid()}\n".encode())
                return self
            except BlockingIOError:
                await asyncio.sleep(0.1)
        os.close(self.fd)
        self.fd = None
        raise TimeoutError(f"Failed to acquire cross-process lock {self.lock_file} within {self.timeout}s")

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def acquire_worker_lifetime_lock(wait_timeout: float = 10.0) -> int:
    """Allow one worker to control the profile, tolerating brief handovers."""
    fd = os.open(WORKER_LIFETIME_LOCK, os.O_CREAT | os.O_RDWR, 0o600)
    deadline = time.monotonic() + wait_timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise RuntimeError("pegasus_persistent_worker_already_running")
            time.sleep(0.1)
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def get_provider_dir() -> Path:
    # 1. Check development path
    dev_path = Path(__file__).resolve().parent / "providers"
    if dev_path.exists():
        return dev_path
    # 2. Check alongside packaged executable path
    exec_path = Path(sys.executable).resolve().parent / "providers"
    if exec_path.exists():
        return exec_path
    # 3. Check App bundle resource path fallbacks
    bundle_path = Path(sys.executable).resolve().parent.parent / "provider-rules"
    if bundle_path.exists():
        return bundle_path
    bundle_path_fallback = Path(__file__).resolve().parent.parent / "provider-rules"
    if bundle_path_fallback.exists():
        return bundle_path_fallback
    return dev_path


PROVIDER_DIR = get_provider_dir()

PROVIDER_URLS = {
    "chatgpt": "https://chatgpt.com/",
    "grok": "https://grok.com/",
    "gemini": "https://gemini.google.com/app",
    "claude": "https://claude.ai/",
    "zai": "https://chat.z.ai/",
    "kimi": "https://www.kimi.ai/",
    "deepseek": "https://chat.deepseek.com/",
    "qwen": "https://chat.qwen.ai/",
}

# Legacy single-command deadlines. Prompt sessions do not use these: once a
# provider accepts a prompt, it may work until completion or explicit user stop.
PROVIDER_TIMEOUTS = {
    "chatgpt": 600.0,
    "grok": 180.0,
    "gemini": 300.0,
    "claude": 120.0,
    "zai": 600.0,
    "kimi": 600.0,
    "deepseek": 600.0,
    "qwen": 300.0,
}

# Preflight mostly waits on already-open tabs; capping it below the provider
# count let one hung provider hold a slot and delay providers queued behind it.
PROVIDER_CONCURRENCY = 8
# Submission covers insert + send + echo check only; tabs are independent and
# the OS clipboard has its own lock. Set PEGASUS_SUBMISSION_CONCURRENCY=1 to
# fall back to fully serial submission.
SUBMISSION_CONCURRENCY = max(1, int(os.environ.get("PEGASUS_SUBMISSION_CONCURRENCY", "3")))
PREFLIGHT_TIMEOUT = 60.0
EARLY_WAKE_AFTER_SECONDS = 6.0
# Waking never abandons a reply; it only nudges a tab that has shown no sign
# of a new turn, so the cadence can be shorter than the slowest providers.
RESPONSE_START_WAKE_SECONDS = 25.0
KEYBOARD_TYPING_MAX_LENGTH = 0
CLIPBOARD_LOCK = asyncio.Lock()
VISIBLE_DIAGNOSTIC = "VISIBLE_DIAGNOSTIC"
HIDDEN_HEADED = "HIDDEN_HEADED"
CDP_HIDDEN_EXPERIMENTAL = "CDP_HIDDEN_EXPERIMENTAL"
HEADLESS_EXPERIMENTAL = "HEADLESS_EXPERIMENTAL"
LEGACY_HEADLESS_NORMAL = "HEADLESS_NORMAL"
SUPPORTED_BROWSER_MODES = {
    VISIBLE_DIAGNOSTIC,
    HIDDEN_HEADED,
    CDP_HIDDEN_EXPERIMENTAL,
    HEADLESS_EXPERIMENTAL,
}
CHROME_EXECUTABLE = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
LEGACY_SIGNED_IN_PROFILE = (
    Path.home() / "Library/Application Support/CouncilClipboard/ChromeProfile"
)
PEGASUS_PROFILE = (
    Path(os.environ.get("PEGASUS_CHROME_PROFILE", "")).expanduser()
    if os.environ.get("PEGASUS_CHROME_PROFILE")
    else (
        LEGACY_SIGNED_IN_PROFILE
        if LEGACY_SIGNED_IN_PROFILE.exists()
        else Path.home() / "Library/Application Support/Pegasus/ChromeProfile"
    )
)
HIDDEN_HEADED_STRATEGY = os.environ.get(
    "PEGASUS_HIDDEN_HEADED_STRATEGY",
    "offscreen",
).lower()
if HIDDEN_HEADED_STRATEGY not in {"offscreen", "hide"}:
    HIDDEN_HEADED_STRATEGY = "offscreen"
_browser_instance: Any | None = None
_browser_mode: str | None = None
_browser_connect_lock = asyncio.Lock()
_blank_tab_claim_lock = asyncio.Lock()
_tab_activation_lock = asyncio.Lock()
_claimed_initial_blank_tab_ids: set[str] = set()
_visibility_guard_task: asyncio.Task | None = None
_hidden_focus_restore_pid: int | None = None

# A native final-response action is the strongest cross-provider completion
# signal available in the browser UI.  If a provider changes its DOM and that
# signal disappears, fall back to a deliberately longer quiet period rather
# than copying after a short pause between reasoning phases. While a stop or
# streaming indicator is still showing, the model may be between thinking
# phases, so the quiet window is stretched much further.
FINAL_SIGNAL_STABLE_SECONDS = 2.4
QUIET_FALLBACK_STABLE_SECONDS = 30.0
ACTIVE_QUIET_FALLBACK_MULTIPLIER = 4


class ProviderPageError(RuntimeError):
    """A provider rendered a positive terminal error instead of an answer."""


def provider_page_error_reason(provider: str, page_text: str) -> str | None:
    normalized = " ".join(page_text.lower().split())
    if provider == "grok":
        if "before limit is gone" in normalized or "upgrade to supergrok" in normalized:
            return "provider_rate_limited"
    if provider == "kimi":
        if "task paused due to system peak" in normalized:
            return "provider_system_peak"
        if "kimi ran into an issue and had to pause this task" in normalized:
            return "provider_task_paused"
    if provider == "claude":
        if "hit your limit for claude messages" in normalized:
            return "provider_rate_limited"
        if "hit your 5-hour message limit" in normalized:
            return "provider_rate_limited"
    return None


async def get_provider_page_error_reason(tab: "uc.Tab", provider: str) -> str | None:
    if provider in {"grok", "claude"}:
        text = await tab.evaluate(
            "document.body?.innerText || ''"
        )
    elif provider == "kimi":
        text = await extract_response_text(tab, provider)
    else:
        return None
    return provider_page_error_reason(provider, text or "")


class ResponseCompletionTracker:
    """Track response quiescence without mistaking a reasoning pause for done."""

    def __init__(
        self,
        final_signal_seconds: float = FINAL_SIGNAL_STABLE_SECONDS,
        quiet_fallback_seconds: float = QUIET_FALLBACK_STABLE_SECONDS,
    ) -> None:
        self.final_signal_seconds = final_signal_seconds
        self.quiet_fallback_seconds = quiet_fallback_seconds
        self.last_text = ""
        self.stable_since: float | None = None
        self.final_signal_since: float | None = None

    def observe(
        self,
        text: str,
        active: bool,
        final_signal: bool,
        now: float,
        allow_quiet_fallback: bool = True,
    ) -> bool:
        text = text.strip()
        if not text or text != self.last_text:
            self.last_text = text
            self.stable_since = None
            self.final_signal_since = None
            return False

        if self.stable_since is None:
            self.stable_since = now

        if final_signal and not active:
            if self.final_signal_since is None:
                self.final_signal_since = now
        else:
            self.final_signal_since = None

        stable_for = now - self.stable_since
        final_for = 0.0 if self.final_signal_since is None else now - self.final_signal_since
        if final_signal and not active and final_for >= self.final_signal_seconds:
            return True
        quiet_seconds = (
            self.quiet_fallback_seconds * ACTIVE_QUIET_FALLBACK_MULTIPLIER
            if active
            else self.quiet_fallback_seconds
        )
        return allow_quiet_fallback and stable_for >= quiet_seconds


# Normalizes selector retrieval from rule sections
def get_selectors(section: dict | None) -> list[str]:
    if not section:
        return []
    selectors = []
    if "primary" in section and section["primary"]:
        selectors.append(section["primary"])
    if "selectors" in section and isinstance(section["selectors"], list):
        selectors.extend(section["selectors"])
    if "primary_after_paste_candidates" in section and isinstance(section["primary_after_paste_candidates"], list):
        selectors.extend(section["primary_after_paste_candidates"])
    if "fallbacks" in section and isinstance(section["fallbacks"], list):
        selectors.extend(section["fallbacks"])
    return [s for s in selectors if isinstance(s, str)]


def is_port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def normalize_browser_mode(mode: str | None) -> str:
    selected = mode or VISIBLE_DIAGNOSTIC
    if selected == LEGACY_HEADLESS_NORMAL:
        selected = HEADLESS_EXPERIMENTAL
    if selected not in SUPPORTED_BROWSER_MODES:
        raise ValueError(f"unsupported_browser_mode:{selected}")
    return selected


def dedicated_chrome_processes() -> list[tuple[int, str]]:
    try:
        output = subprocess.run(
            ["ps", "-axo", "pid=,command="],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    except Exception:
        return []

    profile_arg = f"--user-data-dir={PEGASUS_PROFILE}"
    executable_marker = "Google Chrome.app/Contents/MacOS/Google Chrome"
    matches: list[tuple[int, str]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if executable_marker not in stripped or profile_arg not in stripped:
            continue
        pid_text, _, command = stripped.partition(" ")
        try:
            matches.append((int(pid_text), command))
        except ValueError:
            continue
    return matches


def process_browser_environment(command: str) -> str:
    return HEADLESS_EXPERIMENTAL if "--headless" in command else "HEADED"


def process_launch_mode(command: str) -> str | None:
    if "--pegasus-cdp-hidden-experimental" in command:
        return CDP_HIDDEN_EXPERIMENTAL
    return None


def browser_modes_can_share_process(
    current_mode: str | None,
    requested_mode: str,
) -> bool:
    if current_mode is None:
        return False
    isolated_modes = {
        CDP_HIDDEN_EXPERIMENTAL,
    }
    if isolated_modes.intersection({current_mode, requested_mode}):
        return current_mode == requested_mode
    current_environment = (
        HEADLESS_EXPERIMENTAL
        if current_mode == HEADLESS_EXPERIMENTAL
        else "HEADED"
    )
    requested_environment = (
        HEADLESS_EXPERIMENTAL
        if requested_mode == HEADLESS_EXPERIMENTAL
        else "HEADED"
    )
    return current_environment == requested_environment


def running_application_for_pid(pid: int) -> int | None:
    ctypes.CDLL(
        "/System/Library/Frameworks/AppKit.framework/AppKit"
    )
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    application_class = objc.objc_getClass(b"NSRunningApplication")
    selector = objc.sel_registerName(
        b"runningApplicationWithProcessIdentifier:"
    )
    send = ctypes.CFUNCTYPE(
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
    )(("objc_msgSend", objc))
    application = send(application_class, selector, pid)
    return int(application) if application else None


def running_application_bool(
    application: int,
    selector_name: bytes,
    argument: int | None = None,
) -> bool:
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    selector = objc.sel_registerName(selector_name)
    if argument is None:
        send = ctypes.CFUNCTYPE(
            ctypes.c_bool,
            ctypes.c_void_p,
            ctypes.c_void_p,
        )(("objc_msgSend", objc))
        return bool(send(application, selector))
    send = ctypes.CFUNCTYPE(
        ctypes.c_bool,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
    )(("objc_msgSend", objc))
    return bool(send(application, selector, argument))


def application_hidden(pid: int) -> bool | None:
    try:
        application = running_application_for_pid(pid)
        if application is None:
            return None
        return running_application_bool(application, b"isHidden")
    except Exception:
        pass
    return None


def frontmost_application_pid() -> int | None:
    try:
        completed = subprocess.run(
            [
                "osascript",
                "-e",
                (
                    'tell application "System Events" to get unix id of '
                    "first application process whose frontmost is true"
                ),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        return int(completed.stdout.strip())
    except Exception:
        return None


def remember_external_focus() -> None:
    global _hidden_focus_restore_pid
    current_pid = frontmost_application_pid()
    dedicated_pids = {
        pid
        for pid, _ in dedicated_chrome_processes()
    }
    if current_pid is not None and current_pid not in dedicated_pids:
        _hidden_focus_restore_pid = current_pid


def restore_application_focus(pid: int | None) -> None:
    if pid is None:
        return
    script = f"""
        tell application "System Events"
            tell first application process whose unix id is {pid}
                set frontmost to true
            end tell
        end tell
    """
    subprocess.run(
        ["osascript", "-e", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3.0,
    )


def reveal_dedicated_chrome_windows(pid: int, activate: bool) -> None:
    script = f"""
        tell application "System Events"
            tell first application process whose unix id is {pid}
                set visible to true
                repeat with chromeWindow in windows
                    set position of chromeWindow to {{80, 80}}
                    set size of chromeWindow to {{1280, 800}}
                end repeat
                if {str(activate).lower()} then set frontmost to true
            end tell
        end tell
    """
    try:
        completed = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
    except subprocess.TimeoutExpired:
        log(
            "Dedicated Chrome was revealed, but optional window positioning "
            "timed out. Continuing without repositioning."
        )
        return
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        log(
            "Dedicated Chrome was revealed, but optional window positioning "
            f"failed. Continuing without repositioning: {detail}"
        )


def move_dedicated_chrome_windows_offscreen(pid: int) -> None:
    script = f"""
        tell application "System Events"
            tell first application process whose unix id is {pid}
                repeat with chromeWindow in windows
                    set position of chromeWindow to {{-10000, 0}}
                    set size of chromeWindow to {{1280, 800}}
                end repeat
            end tell
        end tell
    """
    completed = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        timeout=5.0,
    )
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(f"dedicated_browser_offscreen_failed:{detail}")


def set_dedicated_chrome_hidden(hidden: bool, activate: bool = False) -> None:
    processes = dedicated_chrome_processes()
    if not processes:
        raise RuntimeError("dedicated_browser_process_not_found")

    for pid, _ in processes:
        application = running_application_for_pid(pid)
        if application is None:
            raise RuntimeError("dedicated_browser_application_not_found")
        running_application_bool(
            application,
            b"hide" if hidden else b"unhide",
        )

    expected = hidden
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        current_processes = dedicated_chrome_processes()
        states = [application_hidden(pid) for pid, _ in current_processes]
        known = [state for state in states if state is not None]
        if known and all(state == expected for state in known):
            if not hidden:
                for pid, _ in current_processes:
                    reveal_dedicated_chrome_windows(pid, activate)
            else:
                restore_application_focus(_hidden_focus_restore_pid)
            return
        time.sleep(0.1)
    raise RuntimeError(
        "dedicated_browser_hide_timeout" if hidden
        else "dedicated_browser_reveal_timeout"
    )


def unhide_dedicated_chrome_contained() -> None:
    processes = dedicated_chrome_processes()
    if not processes:
        raise RuntimeError("dedicated_browser_process_not_found")

    for pid, _ in processes:
        application = running_application_for_pid(pid)
        if application is None:
            raise RuntimeError("dedicated_browser_application_not_found")
        running_application_bool(application, b"unhide")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        current_processes = dedicated_chrome_processes()
        states = [application_hidden(pid) for pid, _ in current_processes]
        known = [state for state in states if state is not None]
        if known and all(state is False for state in known):
            apply_hidden_headed_containment()
            restore_application_focus(_hidden_focus_restore_pid)
            return
        time.sleep(0.1)
    raise RuntimeError("dedicated_browser_unhide_timeout")


def apply_hidden_headed_containment() -> None:
    if HIDDEN_HEADED_STRATEGY == "offscreen":
        processes = dedicated_chrome_processes()
        for pid, _ in processes:
            move_dedicated_chrome_windows_offscreen(pid)
        if frontmost_application_pid() in {pid for pid, _ in processes}:
            restore_application_focus(_hidden_focus_restore_pid)
        return
    set_dedicated_chrome_hidden(True)


async def hidden_visibility_guard() -> None:
    while _browser_mode == HIDDEN_HEADED:
        try:
            processes = dedicated_chrome_processes()
            if HIDDEN_HEADED_STRATEGY == "offscreen" and processes:
                await asyncio.to_thread(apply_hidden_headed_containment)
            elif processes and any(
                application_hidden(pid) is not True
                for pid, _ in processes
            ):
                await asyncio.to_thread(apply_hidden_headed_containment)
        except Exception as exc:
            log(f"Hidden-headed visibility guard could not re-hide Chrome: {exc}")
        await asyncio.sleep(2.0)


def configure_visibility_guard(browser_mode: str) -> None:
    global _visibility_guard_task
    if _visibility_guard_task is not None:
        _visibility_guard_task.cancel()
        _visibility_guard_task = None
    if (
        browser_mode == HIDDEN_HEADED
        and HIDDEN_HEADED_STRATEGY == "hide"
    ):
        remember_external_focus()
        _visibility_guard_task = asyncio.create_task(hidden_visibility_guard())


def process_browser_mode(command: str, pid: int | None = None) -> str:
    if "--headless" in command:
        return HEADLESS_EXPERIMENTAL
    if pid is not None and application_hidden(pid):
        return HIDDEN_HEADED
    return VISIBLE_DIAGNOSTIC


def reveal_dedicated_chrome() -> None:
    set_dedicated_chrome_hidden(False, activate=True)


def stop_dedicated_chrome(timeout: float = 10.0) -> None:
    processes = dedicated_chrome_processes()
    for pid, _ in processes:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    deadline = time.monotonic() + timeout
    while dedicated_chrome_processes() and time.monotonic() < deadline:
        time.sleep(0.1)

    remaining = dedicated_chrome_processes()
    for pid, _ in remaining:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    if remaining:
        deadline = time.monotonic() + 2.0
        while dedicated_chrome_processes() and time.monotonic() < deadline:
            time.sleep(0.1)
    if dedicated_chrome_processes():
        raise RuntimeError("dedicated_browser_shutdown_timeout")


def chrome_launch_command(port: int, browser_mode: str) -> list[str]:
    browser_mode = normalize_browser_mode(browser_mode)
    cmd = [
        str(CHROME_EXECUTABLE),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={PEGASUS_PROFILE}",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--no-first-run",
        "--no-default-browser-check",
        "--window-size=1280,800",
    ]
    if browser_mode == HEADLESS_EXPERIMENTAL:
        cmd.extend([
            "--headless=new",
            "--hide-scrollbars",
            "--mute-audio",
        ])
    elif browser_mode in {HIDDEN_HEADED, CDP_HIDDEN_EXPERIMENTAL}:
        cmd.extend([
            "--no-startup-window",
        ])
        if browser_mode == CDP_HIDDEN_EXPERIMENTAL:
            cmd.append("--pegasus-cdp-hidden-experimental")
    else:
        cmd.append("--window-position=80,80")
    return cmd


def chrome_process_launch_command(
    port: int,
    browser_mode: str,
) -> list[str]:
    chrome_command = chrome_launch_command(port, browser_mode)
    if browser_mode in {
        HIDDEN_HEADED,
        CDP_HIDDEN_EXPERIMENTAL,
    }:
        return [
            "open",
            "-g",
            "-n",
            "-b",
            "com.google.Chrome",
            "--args",
            *chrome_command[1:],
        ]
    return chrome_command


def launch_chrome_if_needed(
    port: int = 9222,
    browser_mode: str = VISIBLE_DIAGNOSTIC,
) -> bool:
    browser_mode = normalize_browser_mode(browser_mode)
    host = "127.0.0.1"
    processes = dedicated_chrome_processes()
    existing_launch_modes = {
        process_launch_mode(command)
        for _, command in processes
    }
    requested_launch_mode = (
        browser_mode
        if browser_mode in {
            CDP_HIDDEN_EXPERIMENTAL,
        }
        else None
    )
    if processes and existing_launch_modes != {requested_launch_mode} and (
        requested_launch_mode is not None
        or any(mode is not None for mode in existing_launch_modes)
    ):
        stop_dedicated_chrome()
        processes = []
    requested_environment = (
        HEADLESS_EXPERIMENTAL
        if browser_mode == HEADLESS_EXPERIMENTAL
        else "HEADED"
    )
    existing_environments = {
        process_browser_environment(command)
        for _, command in processes
    }

    if (
        processes
        and existing_environments == {requested_environment}
        and is_port_open(host, port)
    ):
        if requested_environment == "HEADED":
            if browser_mode == HIDDEN_HEADED:
                if HIDDEN_HEADED_STRATEGY == "hide":
                    apply_hidden_headed_containment()
            elif browser_mode != CDP_HIDDEN_EXPERIMENTAL:
                reveal_dedicated_chrome()
        return True

    if is_port_open(host, port) and not processes:
        raise RuntimeError(f"browser_debug_port_{port}_owned_by_another_process")

    if processes:
        log(
            "Switching dedicated Pegasus Chrome from "
            f"{','.join(sorted(existing_environments))} to {browser_mode}."
        )
        stop_dedicated_chrome()

    PEGASUS_PROFILE.mkdir(parents=True, exist_ok=True)
    cmd = chrome_process_launch_command(port, browser_mode)
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Wait up to 15 seconds for the requested mode to own the debug port.
    hidden_requested = browser_mode in {
        HIDDEN_HEADED,
    }
    initial_hide_applied = False
    for _ in range(150):
        launched = dedicated_chrome_processes()
        if (
            hidden_requested
            and HIDDEN_HEADED_STRATEGY == "hide"
            and launched
            and not initial_hide_applied
        ):
            try:
                apply_hidden_headed_containment()
                initial_hide_applied = True
            except Exception:
                pass
        if is_port_open(host, port):
            if launched and all(
                process_browser_environment(command) == requested_environment
                for _, command in launched
            ):
                if requested_environment == "HEADED":
                    if browser_mode == HIDDEN_HEADED:
                        if HIDDEN_HEADED_STRATEGY == "hide":
                            apply_hidden_headed_containment()
                    elif browser_mode != CDP_HIDDEN_EXPERIMENTAL:
                        reveal_dedicated_chrome()
                return True
        time.sleep(0.1)
    return False


async def get_browser(
    port: int = 9222,
    browser_mode: str = VISIBLE_DIAGNOSTIC,
) -> "uc.Browser":
    """Return one cached Nodriver connection to the dedicated Pegasus Chrome."""
    global _browser_instance, _browser_mode, _hidden_focus_restore_pid
    browser_mode = normalize_browser_mode(browser_mode)
    if browser_mode == HIDDEN_HEADED:
        remember_external_focus()
    requested_environment = (
        HEADLESS_EXPERIMENTAL
        if browser_mode == HEADLESS_EXPERIMENTAL
        else "HEADED"
    )
    if (
        _browser_instance is not None
        and browser_modes_can_share_process(_browser_mode, browser_mode)
        and is_port_open("127.0.0.1", port)
    ):
        launch_chrome_if_needed(port, browser_mode)
        _browser_mode = browser_mode
        if (
            browser_mode == HIDDEN_HEADED
            and HIDDEN_HEADED_STRATEGY == "offscreen"
        ):
            await contain_browser_windows_offscreen(_browser_instance)
        configure_visibility_guard(browser_mode)
        return _browser_instance

    async with _browser_connect_lock:
        if (
            _browser_instance is not None
            and browser_modes_can_share_process(_browser_mode, browser_mode)
            and is_port_open("127.0.0.1", port)
        ):
            launch_chrome_if_needed(port, browser_mode)
            _browser_mode = browser_mode
            if (
                browser_mode == HIDDEN_HEADED
                and HIDDEN_HEADED_STRATEGY == "offscreen"
            ):
                await contain_browser_windows_offscreen(_browser_instance)
            configure_visibility_guard(browser_mode)
            return _browser_instance

        if _browser_instance is not None and not browser_modes_can_share_process(
            _browser_mode,
            browser_mode,
        ):
            stop_dedicated_chrome()
        _browser_instance = None
        _browser_mode = None
        async with FileLock("pegasus_browser_mode", timeout=20.0):
            if not launch_chrome_if_needed(port, browser_mode):
                raise RuntimeError(
                    f"failed_to_launch_dedicated_browser:{browser_mode}"
                )

        for attempt in range(5):
            try:
                _claimed_initial_blank_tab_ids.clear()
                _browser_instance = await uc.start(host="127.0.0.1", port=port)
                _browser_mode = browser_mode
                if browser_mode == HIDDEN_HEADED:
                    await ensure_hidden_headed_initial_window(_browser_instance)
                    if HIDDEN_HEADED_STRATEGY == "hide":
                        apply_hidden_headed_containment()
                    else:
                        await contain_browser_windows_offscreen(
                            _browser_instance
                        )
                elif browser_mode == CDP_HIDDEN_EXPERIMENTAL:
                    await ensure_cdp_hidden_anchor(_browser_instance)
                configure_visibility_guard(browser_mode)
                log(
                    "Connected persistent worker to Pegasus Chrome "
                    f"on port {port} in {browser_mode}."
                )
                return _browser_instance
            except Exception:
                if attempt == 4:
                    raise
                await asyncio.sleep(0.5)


async def contain_browser_windows_offscreen(browser: "uc.Browser") -> None:
    """Move every normal window in the dedicated CDP browser off-screen."""
    window_ids: set[int] = set()
    for tab in browser.tabs:
        try:
            window_id, _ = await browser.send(
                cdp.browser.get_window_for_target(tab.target.target_id)
            )
            numeric_window_id = int(window_id)
            if numeric_window_id in window_ids:
                continue
            window_ids.add(numeric_window_id)
            await browser.send(
                cdp.browser.set_window_bounds(
                    window_id,
                    cdp.browser.Bounds(
                        left=-10000,
                        top=0,
                        width=1280,
                        height=800,
                    ),
                )
            )
        except Exception as exc:
            log(f"Could not contain one dedicated Chrome window: {exc}")


async def ensure_hidden_headed_initial_window(
    browser: "uc.Browser",
) -> None:
    if browser.tabs:
        return

    if HIDDEN_HEADED_STRATEGY == "hide":
        set_dedicated_chrome_hidden(True)
    target_id = await browser.send(
        cdp.target.create_target(
            "about:blank",
            new_window=True,
            left=-10000,
            top=0,
            width=1280,
            height=800,
            focus=False,
        )
    )
    window_id, _ = await browser.send(
        cdp.browser.get_window_for_target(target_id)
    )
    await browser.send(
        cdp.browser.set_window_bounds(
            window_id,
            cdp.browser.Bounds(
                left=-10000,
                top=0,
                width=1280,
                height=800,
            ),
        )
    )
    await browser.update_targets()
    restore_application_focus(_hidden_focus_restore_pid)


async def ensure_cdp_hidden_anchor(browser: "uc.Browser") -> None:
    if any(
        str(target.target.type_) == "other"
        and (target.url or "") == "about:blank"
        for target in browser.targets
    ):
        return

    remember_external_focus()
    set_dedicated_chrome_hidden(True)
    bootstrap_target_id = None
    try:
        bootstrap_target_id = await browser.send(
            cdp.target.create_target(
                "about:blank",
                new_window=True,
                left=-10000,
                top=0,
                width=1280,
                height=800,
                focus=False,
            )
        )
        await browser.send(
            cdp.target.create_target(
                "about:blank",
                hidden=True,
                background=True,
                focus=False,
            )
        )
        await browser.send(cdp.target.close_target(bootstrap_target_id))
        bootstrap_target_id = None
        await browser.update_targets()
    finally:
        if bootstrap_target_id is not None:
            try:
                await browser.send(cdp.target.close_target(bootstrap_target_id))
            except Exception:
                pass
        set_dedicated_chrome_hidden(False, activate=False)
        restore_application_focus(_hidden_focus_restore_pid)


def load_rule(provider: str) -> dict[str, Any] | None:
    path = PROVIDER_DIR / f"{provider}.rule.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


async def open_background_tab(browser: "uc.Browser", url: str) -> "uc.Tab":
    target_id = await browser.send(
        cdp.target.create_target(
            url,
            background=True,
            focus=False,
        )
    )
    await browser.update_targets()
    connection = next(
        target
        for target in browser.targets
        if target.target.target_id == target_id
    )
    await connection.attach()
    if _browser_mode == HIDDEN_HEADED:
        apply_hidden_headed_containment()
    return connection


async def open_offscreen_window(browser: "uc.Browser", url: str) -> "uc.Tab":
    """Create a normal headed window that remains outside every display."""
    remember_external_focus()
    target_id = await browser.send(
        cdp.target.create_target(
            url,
            new_window=True,
            left=-10000,
            top=0,
            width=1280,
            height=800,
            focus=False,
        )
    )
    window_id, _ = await browser.send(
        cdp.browser.get_window_for_target(target_id)
    )
    await browser.send(
        cdp.browser.set_window_bounds(
            window_id,
            cdp.browser.Bounds(
                left=-10000,
                top=0,
                width=1280,
                height=800,
            ),
        )
    )
    await browser.update_targets()
    connection = next(
        target
        for target in browser.targets
        if target.target.target_id == target_id
    )
    await connection.attach()
    return connection


async def replace_offscreen_window(
    browser: "uc.Browser",
    url: str,
) -> "uc.Tab":
    """Replace one provider's stale window without touching other providers."""
    domain = url.split("//")[-1].split("/")[0]
    async with _blank_tab_claim_lock:
        stale_target_ids = [
            target.target.target_id
            for target in browser.targets
            if domain in (target.url or "")
        ]
        for target_id in stale_target_ids:
            try:
                await browser.send(cdp.target.close_target(target_id))
            except Exception:
                pass
        if stale_target_ids:
            await browser.update_targets()
        return await open_offscreen_window(browser, url)


async def open_cdp_hidden_target(browser: "uc.Browser", url: str) -> "uc.Tab":
    target_id = await browser.send(
        cdp.target.create_target(
            url,
            hidden=True,
            background=True,
            focus=False,
        )
    )
    await browser.update_targets()
    connection = next(
        target
        for target in browser.targets
        if target.target.target_id == target_id
    )
    await connection.attach()
    return connection


async def replace_cdp_hidden_target(
    browser: "uc.Browser",
    url: str,
) -> "uc.Tab":
    domain = url.split("//")[-1].split("/")[0]
    stale_target_ids = [
        target.target.target_id
        for target in browser.targets
        if domain in (target.url or "")
    ]
    for target_id in stale_target_ids:
        try:
            await browser.send(cdp.target.close_target(target_id))
        except Exception:
            pass
    if stale_target_ids:
        await browser.update_targets()
    return await open_cdp_hidden_target(browser, url)


async def wake_tab(browser: "uc.Browser", tab: "uc.Tab") -> "uc.Tab":
    """Briefly activate a background tab so Chrome materialises its live DOM."""
    async with _tab_activation_lock:
        await browser.send(cdp.target.activate_target(tab.target.target_id))
        await asyncio.sleep(1.0)
    await keep_tab_rendering(tab)
    return tab


async def claim_initial_blank_tab(
    browser: "uc.Browser",
    url: str,
) -> "uc.Tab | None":
    async with _blank_tab_claim_lock:
        blank_tab = next(
            (
                tab
                for tab in browser.tabs
                if (tab.url or "") in {
                    "",
                    "about:blank",
                    "chrome://newtab/",
                    "chrome://new-tab-page/",
                }
                and tab.target.target_id not in _claimed_initial_blank_tab_ids
            ),
            None,
        )
        if blank_tab is None:
            return None
        target_id = blank_tab.target.target_id
        _claimed_initial_blank_tab_ids.add(target_id)
        try:
            await blank_tab.get(url)
        except Exception:
            _claimed_initial_blank_tab_ids.discard(target_id)
            raise
        if _browser_mode == HIDDEN_HEADED:
            apply_hidden_headed_containment()
        return blank_tab


async def find_or_open_tab(
    browser: "uc.Browser",
    url: str,
    clean_stale_thread: bool = True,
    preferred_url: str | None = None,
) -> "uc.Tab":
    log(f"Finding or opening tab for URL: {url}")
    # Try finding an existing tab matching the URL domain
    domain = url.split("//")[-1].split("/")[0]
    available_tabs = (
        browser.targets
        if _browser_mode == CDP_HIDDEN_EXPERIMENTAL
        else browser.tabs
    )
    if (
        _browser_mode == CDP_HIDDEN_EXPERIMENTAL
        and clean_stale_thread
        and preferred_url is None
    ):
        log(f"Opening a fresh hidden target for domain '{domain}': {url}")
        return await replace_cdp_hidden_target(browser, url)
    if preferred_url:
        for tab in available_tabs:
            if tab.url == preferred_url:
                log(f"Found exact tab match for '{preferred_url}'.")
                return tab

    for tab in available_tabs:
        if domain in tab.url:
            log(f"Found existing tab matching domain '{domain}': {tab.url}.")
            if _browser_mode == HIDDEN_HEADED:
                return tab
            if clean_stale_thread:
                # If the current tab URL has a subpath of a previous chat thread, force navigation to the clean URL
                clean_url = url
                if "claude.ai" in domain:
                    clean_url = "https://claude.ai/new"
                elif "chatgpt.com" in domain and ("/c/" in tab.url or len(tab.url.split("chatgpt.com")[-1].strip("/")) > 2):
                    clean_url = "https://chatgpt.com/"
                elif "gemini.google.com" in domain and ("/app/" in tab.url and len(tab.url.split("/app/")[-1].strip("/")) > 2):
                    clean_url = "https://gemini.google.com/app"
                elif "deepseek.com" in domain and ("/chat/s/" in tab.url or "/a/chat/" in tab.url or len(tab.url.split("deepseek.com")[-1].strip("/")) > 2):
                    clean_url = "https://chat.deepseek.com/"
                elif "kimi." in domain and "/chat/" in tab.url:
                    clean_url = "https://www.kimi.ai/"
                elif "qwen.ai" in domain and ("/c/" in tab.url or len(tab.url.split("qwen.ai")[-1].strip("/")) > 2):
                    clean_url = "https://chat.qwen.ai/"

                # Navigate to the clean new-chat URL if we are on an old thread
                if clean_url != tab.url:
                    try:
                        log(f"Stale conversation thread detected ({tab.url}). Force navigating to clean landing URL: {clean_url}")
                        await tab.get(clean_url)
                        await wait_for_page_ready(tab, timeout=15.0)
                    except Exception as e:
                        log(f"Failed to navigate tab to clean URL: {str(e)}")
            return tab

    # Otherwise open new tab (always pass new_tab=True to avoid StopIteration)
    if "claude.ai" in url:
        url = "https://claude.ai/new"
    if _browser_mode == CDP_HIDDEN_EXPERIMENTAL:
        log(
            f"No hidden target matching domain '{domain}' found. "
            f"Opening hidden target: {url}"
        )
        return await open_cdp_hidden_target(browser, url)
    if _browser_mode == HIDDEN_HEADED:
        log(
            f"No headed window matching domain '{domain}' found. "
            f"Opening one off-screen window: {url}"
        )
        return await open_offscreen_window(browser, url)
    initial_tab = await claim_initial_blank_tab(browser, url)
    if initial_tab is not None:
        log(f"Claimed initial headed tab for URL: {url}")
        return initial_tab
    log(f"No existing tab matching domain '{domain}' found. Opening new tab: {url}")
    return await open_background_tab(browser, url)


async def keep_tab_rendering(tab: "uc.Tab") -> None:
    """Make a background or off-screen tab render like the foreground one.

    Chrome freezes animation frames (and most timers) for background tabs and
    off-screen windows even with the anti-throttling launch flags, so provider
    UIs stalled until someone looked at them. Focus emulation reports the page
    as visible and focused natively, without patching page JavaScript. The
    setting survives navigation, but is per connection, so it is re-applied
    each time a provider tab is handed out.
    """
    if cdp is None:
        return
    try:
        await tab.send(cdp.emulation.set_focus_emulation_enabled(True))
    except Exception as exc:
        log(f"Focus emulation unavailable for {tab.url} (non-fatal): {exc}")


async def open_provider_tab(
    browser: "uc.Browser",
    url: str,
    clean_stale_thread: bool = True,
    preferred_url: str | None = None,
) -> "uc.Tab":
    tab = await find_or_open_tab(
        browser,
        url,
        clean_stale_thread=clean_stale_thread,
        preferred_url=preferred_url,
    )
    await keep_tab_rendering(tab)
    return tab


async def wait_for_element(tab: "uc.Tab", selectors: list[str], timeout: float = 10.0) -> "uc.Element | None":
    start_time = time.monotonic()
    while time.monotonic() - start_time < timeout:
        for selector in selectors:
            try:
                el = await tab.select(selector, timeout=0)
                if el:
                    return el
            except Exception:
                continue
        await asyncio.sleep(0.5)
    return None


async def wait_for_last_element(tab: "uc.Tab", selectors: list[str], timeout: float = 10.0) -> "uc.Element | None":
    start_time = time.monotonic()
    while time.monotonic() - start_time < timeout:
        for selector in selectors:
            try:
                els = await tab.select_all(selector, timeout=0)
                if els:
                    return els[-1]
            except Exception:
                continue
        await asyncio.sleep(0.5)
    return None


async def count_elements(tab: "uc.Tab", selectors: list[str]) -> int:
    count = 0
    for selector in selectors:
        try:
            els = await tab.select_all(selector, timeout=0)
            if els:
                count = max(count, len(els))
        except Exception:
            pass
    return count


COMPOSER_MARKER_SELECTOR = "[data-pegasus-composer]"

# Rule selectors go stale whenever a provider ships a redesign, so the composer
# is located in three passes: visible rule matches, then a scored scan of every
# visible editable on the page, then hidden rule matches as a last resort. The
# winner is tagged so every later step targets the exact same element.
COMPOSER_LOCATOR_JS = """
((selectors) => {
    const EDITABLE = 'textarea, [contenteditable="true"], [contenteditable="plaintext-only"], [contenteditable=""]';
    const isEditable = el => el.matches(EDITABLE) && !el.disabled && !el.readOnly &&
        el.getAttribute('aria-disabled') !== 'true';
    const visible = el => {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return rect.width >= 40 && rect.height >= 12 &&
            style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity || 1) > 0.05 && !el.closest('[aria-hidden="true"]');
    };
    const resolve = el => {
        if (isEditable(el)) return el;
        return Array.from(el.querySelectorAll(EDITABLE)).find(isEditable) || null;
    };
    const mark = (el, how) => {
        document.querySelectorAll('[data-pegasus-composer]').forEach(other => {
            if (other !== el) other.removeAttribute('data-pegasus-composer');
        });
        el.setAttribute('data-pegasus-composer', how);
        return how;
    };
    const ruleMatches = [];
    for (const selector of selectors) {
        let found = [];
        try { found = Array.from(document.querySelectorAll(selector)); } catch (e) { continue; }
        for (const el of found) {
            const target = resolve(el);
            if (target && !ruleMatches.includes(target)) ruleMatches.push(target);
        }
    }
    const visibleRule = ruleMatches.find(visible);
    if (visibleRule) return mark(visibleRule, 'rule');

    const hint = /(message|ask|prompt|chat|type|send|help|anything)/i;
    const scored = Array.from(document.querySelectorAll(EDITABLE))
        .filter(el => isEditable(el) && visible(el) && el.getAttribute('tabindex') !== '-1')
        .filter(el => !el.closest('[data-message-author-role], .message-edit, [class*="edit-message"]'))
        .map(el => {
            const rect = el.getBoundingClientRect();
            const label = [
                el.getAttribute('placeholder'), el.getAttribute('aria-label'),
                el.getAttribute('data-placeholder'), el.id, el.className,
            ].filter(v => typeof v === 'string').join(' ');
            let score = Math.min(rect.width, 1200) / 12;
            if (hint.test(label)) score += 60;
            if (el.getAttribute('role') === 'textbox' || el.tagName === 'TEXTAREA') score += 20;
            if (el.closest('form')) score += 15;
            if (rect.top > window.innerHeight * 0.35) score += 25;
            if (document.activeElement === el) score += 10;
            return { el, score };
        })
        .sort((a, b) => b.score - a.score);
    if (scored.length) return mark(scored[0].el, 'heuristic');
    if (ruleMatches.length) return mark(ruleMatches[0], 'rule_hidden');
    return '';
})
"""


async def find_composer(
    tab: "uc.Tab",
    selectors: list[str],
    timeout: float = 10.0,
) -> "uc.Element | None":
    """Locate the prompt composer, falling back past stale rule selectors."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            how = await tab.evaluate(
                f"({COMPOSER_LOCATOR_JS})({json.dumps(selectors)})"
            )
            if how:
                el = await tab.select(COMPOSER_MARKER_SELECTOR, timeout=0)
                if el:
                    if how != "rule":
                        log(f"Composer located via {how} fallback (rule selectors: {selectors[:1]})")
                    return el
        except Exception as exc:
            log(f"Composer lookup tick failed (non-fatal): {exc}")
        if time.monotonic() >= deadline:
            return None
        await asyncio.sleep(0.4)


async def wait_for_page_ready(tab: "uc.Tab", timeout: float = 20.0) -> bool:
    start_time = time.monotonic()
    while time.monotonic() - start_time < timeout:
        try:
            ready_state = await tab.evaluate("document.readyState")
            if ready_state == "complete":
                return True
        except Exception:
            pass
        await asyncio.sleep(0.25)
    return False


QWEN_PREFERRED_MODEL = "Qwen3.8-Max"

# Model labels are compared with spacing and punctuation removed so
# "Qwen3.8-Max", "Qwen 3.8 Max" and "qwen3.8max" all match.
QWEN_MODEL_JS = """
((preferred, action) => {
    const norm = text => (text || '').toLowerCase().replace(/[^a-z0-9.]/g, '');
    const want = norm(preferred);
    const visible = el => {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return rect.width > 0 && rect.height > 0 &&
            style.display !== 'none' && style.visibility !== 'hidden';
    };
    const trigger = document.querySelector('[aria-label="Select Model"], .wms-trigger');
    const current = norm(trigger?.querySelector('.wms-trigger__text')?.innerText || trigger?.innerText);
    if (action === 'current') return current;
    if (action === 'open') {
        if (!trigger) return false;
        const target = trigger.closest('.ant-dropdown-trigger') || trigger;
        for (const type of ['mouseover', 'mouseenter', 'pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click']) {
            target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, view: window }));
        }
        return true;
    }
    const firstLine = el => norm((el.innerText || '').split('\\n')[0]);
    const candidates = Array.from(document.querySelectorAll(
        '[role="option"], [role="menuitem"], .ant-dropdown li, .ant-dropdown [class*="item"], [class*="model-item"], [class*="wms-"] [class*="item"]'
    )).filter(el => visible(el) && !trigger?.contains(el));
    const exact = candidates.filter(el => firstLine(el) === want);
    const loose = candidates.filter(el => firstLine(el).startsWith(want));
    const pick = (exact.length ? exact : loose)
        .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
    if (!pick) return false;
    pick.scrollIntoView({ block: 'nearest' });
    pick.click();
    return true;
})
"""


async def select_qwen_model(tab: "uc.Tab", preferred: str = QWEN_PREFERRED_MODEL) -> bool:
    """Select the preferred Qwen model from the top-left model dropdown."""
    want = "".join(ch for ch in preferred.lower() if ch.isalnum() or ch == ".")

    async def run(action: str) -> Any:
        return await tab.evaluate(f"({QWEN_MODEL_JS})({json.dumps(preferred)}, {json.dumps(action)})")

    # The header trigger renders after the composer on cold loads.
    current = ""
    for _ in range(10):
        current = await run("current")
        if current:
            break
        await asyncio.sleep(0.3)
    if current == want:
        log(f"Qwen model already set to {preferred}.")
        return True
    if not current:
        log("Qwen model selector not found; continuing with the page default.")
        return False

    for attempt in range(3):
        if not await run("open"):
            break
        for _ in range(8):
            await asyncio.sleep(0.25)
            if await run("pick"):
                await asyncio.sleep(0.4)
                current = await run("current")
                if current == want:
                    log(f"Selected Qwen model {preferred}.")
                    return True
                break
        await tab.evaluate(
            "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))"
        )
        await asyncio.sleep(0.3)
    log(f"Could not select Qwen model {preferred} (current: {current}); continuing.")
    return False


async def prepare_provider_composer(tab: "uc.Tab", provider: str) -> None:
    """Apply provider-owned settings needed for reliable normal chat."""
    if provider == "zai":
        disabled = await tab.evaluate("""
        (() => {
            const toggle = document.querySelector('[aria-label="Deep think enabled"] button[data-autothink="true"]');
            if (!toggle) return false;
            toggle.click();
            return true;
        })()
        """)
        if disabled:
            log("Disabled Z.ai Deep Think for prompt reliability.")
            await asyncio.sleep(0.3)
        return

    if provider == "qwen":
        await select_qwen_model(tab)
        return

    if provider != "kimi":
        return

    current = await tab.evaluate(
        "document.querySelector('.current-model')?.innerText?.trim() || ''"
    )
    if current:
        log(f"Using Kimi's current available model: {current}")


async def scroll_to_bottom(tab: "uc.Tab") -> None:
    try:
        await tab.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    except Exception:
        pass


async def insert_prompt_text(tab: "uc.Tab", input_el: "uc.Element", prompt: str, provider: str = "") -> str:
    """Insert prompt text into the active model composer.

    Short prompts are typed to mimic normal user input. Long composed prompts are
    inserted in one DOM operation because browser typing is too slow and fragile
    for multi-response follow-up prompts.
    """
    await input_el.focus()
    try:
        await input_el.clear_input()
    except Exception as e:
        log(f"Failed to clear input (non-fatal): {str(e)}")

    if provider in {"deepseek", "kimi"} and cdp is not None:
        # These composers keep framework-owned editor state that a direct DOM
        # value assignment does not reliably update. CDP insertText follows the
        # browser's native editing path without slow per-character automation.
        await tab.send(cdp.input_.dispatch_key_event(
            "rawKeyDown",
            modifiers=4,
            key="a",
            code="KeyA",
            windows_virtual_key_code=65,
            native_virtual_key_code=0,
        ))
        await tab.send(cdp.input_.dispatch_key_event(
            "keyUp",
            modifiers=4,
            key="a",
            code="KeyA",
            windows_virtual_key_code=65,
            native_virtual_key_code=0,
        ))
        await tab.send(cdp.input_.dispatch_key_event(
            "keyDown",
            key="Backspace",
            code="Backspace",
            windows_virtual_key_code=8,
            native_virtual_key_code=51,
        ))
        await tab.send(cdp.input_.dispatch_key_event(
            "keyUp",
            key="Backspace",
            code="Backspace",
            windows_virtual_key_code=8,
            native_virtual_key_code=51,
        ))
        await tab.send(cdp.input_.insert_text(prompt))
        await asyncio.sleep(0.2)
        visible_length = await tab.evaluate("""
        (() => {
            const el = document.activeElement;
            if (!el) return 0;
            const current = el.isContentEditable ? el.innerText : el.value;
            return current ? current.length : 0;
        })()
        """)
        if int(visible_length or 0) < min(len(prompt), 100):
            raise RuntimeError(
                f"native_prompt_insert_failed:{provider}: "
                f"visible_length={visible_length}, expected_length={len(prompt)}"
            )
        method = "cdp_insert_text"
    elif 0 < len(prompt) <= KEYBOARD_TYPING_MAX_LENGTH:
        await input_el.send_keys(prompt)
        method = "typed"
    else:
        method = "bulk_insert"
        inserted_raw = await tab.evaluate(f"""
        JSON.stringify(((txt) => {{
            const el = document.activeElement;
            if (!el) return {{ ok: false, length: 0 }};

            el.focus();
            if (el.contentEditable === 'true' || el.getAttribute('contenteditable') === 'true') {{
                el.innerHTML = '';
                const ok = document.execCommand && document.execCommand('insertText', false, txt);
                if (!ok || !el.innerText.trim()) {{
                    el.innerText = txt;
                }}
            }} else {{
                const proto = el.tagName === 'TEXTAREA'
                    ? window.HTMLTextAreaElement.prototype
                    : window.HTMLInputElement.prototype;
                const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
                if (descriptor && descriptor.set) {{
                    descriptor.set.call(el, '');
                    descriptor.set.call(el, txt);
                }} else {{
                    el.value = txt;
                }}
                el.setSelectionRange(el.value.length, el.value.length);
            }}

            el.dispatchEvent(new InputEvent('beforeinput', {{
                bubbles: true,
                cancelable: true,
                inputType: 'insertText',
                data: txt
            }}));
            el.dispatchEvent(new InputEvent('input', {{
                bubbles: true,
                inputType: 'insertText',
                data: txt
            }}));
            el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            el.dispatchEvent(new KeyboardEvent('keydown', {{ bubbles: true, key: ' ' }}));
            el.dispatchEvent(new KeyboardEvent('keyup', {{ bubbles: true, key: ' ' }}));
            const current = (el.contentEditable === 'true' || el.getAttribute('contenteditable') === 'true')
                ? el.innerText
                : el.value;
            return {{ ok: !!current && current.length >= Math.min(txt.length, 100), length: current ? current.length : 0 }};
        }})({repr(prompt)}))
        """)
        try:
            inserted = json.loads(inserted_raw) if isinstance(inserted_raw, str) else inserted_raw
        except Exception:
            inserted = inserted_raw
        inserted_ok = bool(inserted.get("ok")) if isinstance(inserted, dict) else bool(inserted)
        inserted_len = inserted.get("length") if isinstance(inserted, dict) else "unknown"
        log(f"Bulk insert verification for {provider or 'provider'}: ok={inserted_ok}, visible_length={inserted_len}, expected_length={len(prompt)}")
        if not inserted_ok:
            paste_ok, paste_len = await paste_prompt_text(tab, input_el, prompt)
            log(f"Paste fallback verification for {provider or 'provider'}: ok={paste_ok}, visible_length={paste_len}, expected_length={len(prompt)}")
            if not paste_ok:
                raise RuntimeError(
                    f"long_prompt_insert_failed:{provider or 'provider'}: visible_length={paste_len}, expected_length={len(prompt)}"
                )
            method = "clipboard_paste_fallback"

    try:
        log("Dispatching events to enable send button...")
        js_dispatch = """
        ((txt) => {
            const el = document.activeElement;
            if (!el) return;
            const current = (el.contentEditable === 'true' || el.getAttribute('contenteditable') === 'true')
                ? el.innerText
                : el.value;
            if (!current || !current.trim()) {
                if (el.contentEditable === 'true' || el.getAttribute('contenteditable') === 'true') {
                    el.innerText = txt;
                } else {
                    el.value = txt;
                }
            }
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, key: ' ' }));
            el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: ' ' }));
        })
        """
        await tab.evaluate(f"({js_dispatch})({repr(prompt)})")
    except Exception as e:
        log(f"Event dispatch exception (non-fatal): {str(e)}")

    log(f"Prompt inserted using method={method}, length={len(prompt)}")
    return method


async def paste_prompt_text(tab: "uc.Tab", input_el: "uc.Element", prompt: str) -> tuple[bool, int]:
    """Paste long prompt text into the focused composer and verify visible length."""
    async with CLIPBOARD_LOCK:
        previous_clipboard = read_clipboard()
        _set_clipboard(prompt)
        try:
            await input_el.focus()
            await asyncio.sleep(0.1)
            if cdp is None:
                return False, 0
            await tab.send(cdp.input_.dispatch_key_event(
                "rawKeyDown",
                modifiers=4,
                key="v",
                code="KeyV",
                windows_virtual_key_code=86,
                native_virtual_key_code=9,
            ))
            await tab.send(cdp.input_.dispatch_key_event(
                "keyUp",
                modifiers=4,
                key="v",
                code="KeyV",
                windows_virtual_key_code=86,
                native_virtual_key_code=9,
            ))
            await asyncio.sleep(0.3)
            length_raw = await tab.evaluate("""
            (() => {
                const el = document.activeElement;
                if (!el) return 0;
                const current = (el.contentEditable === 'true' || el.getAttribute('contenteditable') === 'true')
                    ? el.innerText
                    : el.value;
                return current ? current.length : 0;
            })()
            """)
            try:
                visible_length = int(length_raw or 0)
            except Exception:
                visible_length = 0
            return visible_length >= min(len(prompt), 100), visible_length
        finally:
            _set_clipboard(previous_clipboard)


async def wait_for_send_ready(
    tab: "uc.Tab",
    input_selectors: list[str],
    send_selectors: list[str],
    timeout: float = 5.0,
) -> bool:
    """Wait for prompt text plus an enabled send control, without fixed sleeps."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            ready = await tab.evaluate(f"""
            (() => {{
                const inputSelectors = {json.dumps(input_selectors)};
                const sendSelectors = {json.dumps(send_selectors)};
                const input = inputSelectors.map(selector => document.querySelector(selector)).find(Boolean);
                const send = sendSelectors.map(selector => document.querySelector(selector)).find(Boolean);
                if (!input || !send) return false;
                const value = input.isContentEditable ? input.innerText : input.value;
                const style = window.getComputedStyle(send);
                const visible = send.getBoundingClientRect().width > 0 &&
                    send.getBoundingClientRect().height > 0 &&
                    style.display !== 'none' && style.visibility !== 'hidden';
                const disabled = send.disabled || send.getAttribute('aria-disabled') === 'true' ||
                    send.classList.contains('disabled');
                return !!(value && value.trim() && visible && !disabled);
            }})()
            """)
            if ready:
                return True
        except Exception:
            pass
        await asyncio.sleep(0.1)
    return False


async def send_prompt_on_loaded_tab(
    tab: "uc.Tab",
    provider: str,
    prompt: str,
    rule: dict[str, Any],
    provider_states: dict[str, dict[str, Any]],
    session_id: str,
    input_el: Any | None = None,
) -> bool:
    input_selectors = get_selectors(rule.get("input"))
    log(f"[{provider}] Locating current input textbox using selectors: {input_selectors}")
    current_input = await find_composer(tab, input_selectors, timeout=8)
    # Later readiness/echo checks query the DOM directly; lead with the
    # element find_composer tagged so they agree with what was filled.
    input_selectors = [COMPOSER_MARKER_SELECTOR, *input_selectors]
    input_el = current_input or input_el
    if not input_el:
        log(f"[{provider}] Error: Input textbox not found")
        provider_states[provider]["status"] = "error"
        provider_states[provider]["reason"] = "input_textbox_not_found"
        return False

    emit_session_event(session_id, {
        "kind": "tab_opened",
        "provider": provider,
        "promptNodeId": session_id,
    })

    before_sig = await get_conversation_signature(tab, provider)
    log(f"[{provider}] Captured beforeSig: {before_sig}")
    provider_states[provider]["before_sig"] = before_sig

    log(f"[{provider}] Focusing and inserting prompt...")
    try:
        insert_method = await insert_prompt_text(tab, input_el, prompt, provider)
    except Exception as exc:
        if "No node with given id" not in str(exc):
            raise
        input_el = await find_composer(tab, input_selectors, timeout=8)
        if not input_el:
            raise
        insert_method = await insert_prompt_text(tab, input_el, prompt, provider)
    provider_states[provider]["prompt_insert_method"] = insert_method

    emit_session_event(session_id, {
        "kind": "prompt_injected",
        "provider": provider,
        "promptNodeId": session_id,
    })

    send_selectors = get_selectors(rule.get("send"))
    prompt_submitted = False
    send_ready = await wait_for_send_ready(tab, input_selectors, send_selectors, timeout=5.0)
    log(f"[{provider}] Send readiness: {send_ready}")

    log(f"[{provider}] Try 1: Clicking send button using selectors: {send_selectors}")
    send_el = await wait_for_element(tab, send_selectors, timeout=3)
    if send_el:
        try:
            sel_query = send_selectors[0].replace("'", "\\'")
            is_disabled = await tab.evaluate(f"document.querySelector('{sel_query}')?.disabled")
            log(f"[{provider}] Send button disabled state: {is_disabled}")
            if not is_disabled:
                await send_el.click()
                log(f"[{provider}] Clicked send button. Verifying echo...")
                prompt_submitted = await wait_until_submission_observed(
                    tab,
                    provider,
                    prompt,
                    before_sig,
                    input_selectors,
                    timeout=8.0 if provider == "gemini" else 4.0,
                )
                if prompt_submitted:
                    log(f"[{provider}] Prompt submission detected after click.")
        except Exception as e:
            log(f"[{provider}] Click attempt failed: {str(e)}")

    if not prompt_submitted:
        log(f"[{provider}] Try 2: Attempting JS click on send buttons...")
        for sel in send_selectors:
            try:
                sel_query = sel.replace("'", "\\'")
                await tab.evaluate(f"document.querySelector('{sel_query}')?.click()")
                log(f"[{provider}] JS clicked selector: {sel}. Verifying echo...")
                prompt_submitted = await wait_until_submission_observed(
                    tab, provider, prompt, before_sig, input_selectors, timeout=1.0
                )
                if prompt_submitted:
                    log(f"[{provider}] Prompt submission detected after JS click.")
                if prompt_submitted:
                    break
            except Exception as e:
                log(f"[{provider}] JS click on {sel} failed: {str(e)}")

    if not prompt_submitted:
        log(f"[{provider}] Try 3: Pressing Enter key on input field...")
        try:
            await input_el.focus()
            await input_el.send_keys("\n")
            log(f"[{provider}] Sent Enter key. Verifying echo...")
            prompt_submitted = await wait_until_submission_observed(
                tab, provider, prompt, before_sig, input_selectors, timeout=1.0
            )
            if prompt_submitted:
                log(f"[{provider}] Prompt submission detected after Enter key.")
        except Exception as e:
            log(f"[{provider}] Enter keypress failed: {str(e)}")

    if not prompt_submitted:
        log(f"[{provider}] Try 4: Dispatching Keydown Enter Event...")
        try:
            await input_el.focus()
            await tab.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true}))")
            log(f"[{provider}] Dispatched Keydown Enter Event. Verifying echo...")
            prompt_submitted = await wait_until_submission_observed(
                tab, provider, prompt, before_sig, input_selectors, timeout=1.0
            )
            if prompt_submitted:
                log(f"[{provider}] Prompt submission detected after Keydown Enter event.")
        except Exception as e:
            log(f"[{provider}] Keydown Enter dispatch failed: {str(e)}")

    prompt_echo_verified = prompt_submitted or await wait_until_user_prompt_appears(
        tab, provider, prompt, before_sig, timeout=4.0
    )
    log(f"[{provider}] Prompt echo verified: {prompt_echo_verified}")

    after_send_sig = await get_conversation_signature(tab, provider)
    log(f"[{provider}] Captured after_send_sig: {after_send_sig}")
    provider_states[provider]["after_send_sig"] = after_send_sig

    if prompt_submitted or prompt_echo_verified:
        emit_session_event(session_id, {
            "kind": "prompt_sent",
            "provider": provider,
            "promptNodeId": session_id,
        })
        log(f"[{provider}] Successfully submitted prompt.")
        provider_states[provider]["status"] = "submitted"
        provider_states[provider]["ok"] = True
        provider_states[provider]["active_tab_url"] = tab.url
        return True

    log(f"[{provider}] Failed to verify prompt submission.")
    provider_states[provider]["status"] = "error"
    provider_states[provider]["reason"] = "send_verification_failed"
    provider_states[provider]["error"] = "Failed to submit prompt (prompt echo not verified)."
    return False


async def wait_until_submission_observed(
    tab: "uc.Tab",
    provider: str,
    prompt: str,
    before_sig: dict[str, Any],
    input_selectors: list[str],
    timeout: float,
) -> bool:
    """Confirm one submission without issuing duplicate clicks during navigation."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await wait_until_user_prompt_appears(
            tab, provider, prompt, before_sig, timeout=0.4
        ):
            return True
        if provider in ("deepseek", "gemini"):
            try:
                observed = await tab.evaluate(f"""
                (() => {{
                    const provider = {json.dumps(provider)};
                    const selectors = {json.dumps(input_selectors)};
                    const input = selectors.map(selector => document.querySelector(selector)).find(Boolean);
                    const value = input ? (input.value || input.innerText || '').trim() : '';
                    if (provider === 'deepseek') {{
                        return location.pathname.includes('/a/chat/') && value.length === 0;
                    }}
                    const submittedPath = location.pathname.startsWith('/app/') &&
                        location.pathname.length > 5;
                    const queryVisible = !!document.querySelector(
                        'user-query, .query-content, .query-container'
                    );
                    const responseStarted = !!document.querySelector('model-response');
                    const stopVisible = Array.from(document.querySelectorAll('button')).some(button =>
                        /stop response/i.test(`${{button.getAttribute('aria-label') || ''}} ${{button.innerText || ''}}`)
                    );
                    return value.length === 0 &&
                        (submittedPath || queryVisible || responseStarted || stopVisible);
                }})()
                """)
                if observed:
                    return True
            except Exception:
                pass
        await asyncio.sleep(0.1)
    return False


# ---------------------------------------------------------------------------
# CONVERSATION SIGNATURE: before/after state verification
# ---------------------------------------------------------------------------

def _hash_text(text: str) -> str:
    """Return a short hash of text for comparison."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


def completion_contract(prompt: str, session_id: str) -> tuple[str, str, bool]:
    """Return submitted prompt, positive final marker, and whether to strip it."""
    if "PEGASUS_COMPLETE" in prompt:
        return prompt, "PEGASUS_COMPLETE", False
    digest = hashlib.sha256(
        f"{session_id}\0{prompt}".encode("utf-8", errors="replace")
    ).hexdigest()[:12].upper()
    marker = f"PEGASUS_COMPLETE_{digest}"
    contracted_prompt = (
        "Complete the user request between USER_REQUEST tags.\n"
        "The completion marker below is transport metadata, not part of the "
        "requested answer. Even if the request asks for exact wording or says "
        "to end with other text, append the marker on its own final line after "
        "the complete answer. Do not write anything after the marker.\n\n"
        f"<USER_REQUEST>\n{prompt.rstrip()}\n</USER_REQUEST>\n\n"
        f"Required final transport line: {marker}"
    )
    return contracted_prompt, marker, True


def remove_completion_marker(text: str, marker: str) -> str:
    marker_index = text.rfind(marker)
    if marker_index < 0:
        return text.strip()
    return text[:marker_index].rstrip()


# ChatGPT has shipped several turn layouts; resolve turns once, newest last,
# so signature, echo, activity and extraction always agree.
CHATGPT_TURNS_JS = """
    const chatgptTurns = () => {
        const legacy = Array.from(document.querySelectorAll('section[data-testid^="conversation-turn-"]'));
        if (legacy.length) {
            return {
                users: legacy.map(t => t.querySelector('[data-message-author-role="user"]')).filter(Boolean),
                assistants: legacy
                    .filter(t => t.querySelector('[data-message-author-role="assistant"]') || t.querySelector('.markdown'))
                    .map(t => ({ unit: t, text: t.querySelector('[data-message-author-role="assistant"]') || t.querySelector('.markdown') })),
            };
        }
        const users = Array.from(document.querySelectorAll('[data-chatgpt-search-unit-key$=":user"]'))
            .map(u => u.querySelector('[data-user-message-bubble="true"]') || u);
        const assistants = Array.from(document.querySelectorAll('[data-chatgpt-search-unit-key$=":assistant"]'))
            .map(a => ({ unit: a, text: a.querySelector('[data-markdown-text-style="assistant-message"]') || a }));
        if (users.length || assistants.length) return { users, assistants };
        return {
            users: Array.from(document.querySelectorAll('[data-message-author-role="user"]')),
            assistants: Array.from(document.querySelectorAll('[data-message-author-role="assistant"]')).map(a => ({ unit: a, text: a })),
        };
    };
    const chatgptFinalSignal = (last, visible) => {
        if (!last) return false;
        if (Array.from(last.unit.querySelectorAll('button[data-testid="copy-turn-action-button"]')).some(visible)) return true;
        // Newer layouts render the action bar as a sibling after the turn.
        return Array.from(document.querySelectorAll(
            'button[aria-label="Rate response"], button[aria-label="Regenerate response"]'
        )).some(button => visible(button) &&
            (last.unit.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING));
    };
"""


async def get_conversation_signature(tab: "uc.Tab", provider: str) -> dict[str, Any]:
    """Capture the current conversation state BEFORE sending a prompt.

    Returns a signature dict with:
      - assistant_count: number of assistant messages
      - last_assistant_text_hash: hash of the last assistant message text
      - last_user_text_hash: hash of the last user message text
    """
    sig = {
        "assistant_count": 0,
        "user_count": 0,
        "final_action_count": 0,
        "last_assistant_text_hash": "",
        "last_user_text_hash": "",
    }

    try:
        if provider == "deepseek":
            js = """
            (() => {
                const msgs = Array.from(document.querySelectorAll('div.ds-message'));
                const assistants = msgs.filter(m => m.querySelector('.ds-assistant-message-main-content'));
                const users = msgs.filter(m => !m.querySelector('.ds-assistant-message-main-content'));
                const lastAssistant = assistants.length ? assistants[assistants.length - 1] : null;
                const lastUser = users.length ? users[users.length - 1] : null;
                const aText = lastAssistant ? (lastAssistant.querySelector('.ds-assistant-message-main-content')?.innerText || '').trim() : '';
                const uText = lastUser ? lastUser.innerText.trim() : '';
                const visible = element => {
                    const rect = element.getBoundingClientRect();
                    const style = window.getComputedStyle(element);
                    return rect.width > 0 && rect.height > 0 &&
                        style.display !== 'none' && style.visibility !== 'hidden';
                };
                const finalActions = Array.from(document.querySelectorAll(
                    'div[role="button"].ds-button--iconLabelTertiary'
                )).filter(visible);
                return JSON.stringify({
                    assistant_count: assistants.length,
                    user_count: users.length,
                    final_action_count: finalActions.length,
                    last_assistant_text: aText,
                    last_user_text: uText
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["user_count"] = data.get("user_count", 0)
                sig["final_action_count"] = data.get("final_action_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "zai":
            js = """
            (() => {
                const assistants = Array.from(document.querySelectorAll('div.chat-assistant'));
                const users = Array.from(document.querySelectorAll('div.chat-user, div.chat-human'));
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                const lastU = users.length ? users[users.length - 1] : null;
                return JSON.stringify({
                    assistant_count: assistants.length,
                    user_count: users.length,
                    last_assistant_text: lastA ? lastA.innerText.trim() : '',
                    last_user_text: lastU ? lastU.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["user_count"] = data.get("user_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "qwen":
            js = """
            (() => {
                const assistants = Array.from(document.querySelectorAll('.qwen-chat-message-assistant'));
                const users = Array.from(document.querySelectorAll('.qwen-chat-message-user'));
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                const lastU = users.length ? users[users.length - 1] : null;
                const assistantContent = lastA ? lastA.querySelector('.response-message-content') : null;
                const userContent = lastU ? lastU.querySelector('.user-message-content') : null;
                return JSON.stringify({
                    assistant_count: assistants.length,
                    user_count: users.length,
                    last_assistant_text: assistantContent ? assistantContent.innerText.trim() : '',
                    last_user_text: userContent ? userContent.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["user_count"] = data.get("user_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "chatgpt":
            js = """
            (() => {
                /*CHATGPT_TURNS*/
                const { users, assistants } = chatgptTurns();
                const lastA = assistants.at(-1);
                const lastU = users.at(-1);
                return JSON.stringify({
                    assistant_count: assistants.length,
                    user_count: users.length,
                    last_assistant_text: lastA ? lastA.text.innerText.trim() : '',
                    last_user_text: lastU ? lastU.innerText.trim() : ''
                });
            })()
            """.replace("/*CHATGPT_TURNS*/", CHATGPT_TURNS_JS)
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["user_count"] = data.get("user_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "grok":
            js = """
            (() => {
                const responses = Array.from(document.querySelectorAll('[data-testid="assistant-message"], [data-testid="grokResponse"], .response-content-markdown'));
                const userMsgs = Array.from(document.querySelectorAll('[data-testid="user-message"], [data-testid="userMessage"], [data-testid="grokPrompt"]'));
                const lastR = responses.length ? responses[responses.length - 1] : null;
                const lastU = userMsgs.length ? userMsgs[userMsgs.length - 1] : null;
                return JSON.stringify({
                    assistant_count: responses.length,
                    last_assistant_text: lastR ? lastR.innerText.trim() : '',
                    last_user_text: lastU ? lastU.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "claude":
            js = """
            (() => {
                const msgs = Array.from(document.querySelectorAll('[data-testid="assistant-message"], [data-is-streaming]'));
                const userMsgs = Array.from(document.querySelectorAll('[data-testid="user-message"]'));
                const lastA = msgs.length ? msgs[msgs.length - 1] : null;
                const lastU = userMsgs.length ? userMsgs[userMsgs.length - 1] : null;
                return JSON.stringify({
                    assistant_count: msgs.length,
                    last_assistant_text: lastA ? lastA.innerText.trim() : '',
                    last_user_text: lastU ? lastU.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "gemini":
            js = """
            (() => {
                const responses = Array.from(document.querySelectorAll('model-response'));
                const queries = Array.from(document.querySelectorAll('.query-content, user-query, .query-container'));
                const lastR = responses.length ? responses[responses.length - 1] : null;
                const lastQ = queries.length ? queries[queries.length - 1] : null;
                return JSON.stringify({
                    assistant_count: responses.length,
                    last_assistant_text: lastR ? lastR.innerText.trim() : '',
                    last_user_text: lastQ ? lastQ.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "kimi":
            js = """
            (() => {
                const assistants = Array.from(document.querySelectorAll('.segment.segment-assistant, .segment-assistant'));
                const users = Array.from(document.querySelectorAll('.segment.segment-user, .segment-user'));
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                const lastU = users.length ? users[users.length - 1] : null;

                let aText = '';
                if (lastA) {
                    const content = lastA.querySelector('.segment-content, .segment-error, .markdown-container');
                    aText = content ? content.innerText.trim() : lastA.innerText.trim();
                }
                let uText = '';
                if (lastU) {
                    const content = lastU.querySelector('.segment-content');
                    uText = content ? content.innerText.trim() : lastU.innerText.trim();
                }

                return JSON.stringify({
                    assistant_count: assistants.length,
                    last_assistant_text: aText,
                    last_user_text: uText
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

        elif provider == "smoke":
            js = """
            (() => {
                const users = Array.from(document.querySelectorAll('.user-turn'));
                const assistants = Array.from(document.querySelectorAll('.assistant-turn'));
                const lastU = users.length ? users[users.length - 1] : null;
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                return JSON.stringify({
                    assistant_count: assistants.length,
                    last_assistant_text: lastA ? lastA.innerText.trim() : '',
                    last_user_text: lastU ? lastU.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
                sig["last_assistant_text_hash"] = _hash_text(data.get("last_assistant_text", ""))
                sig["last_user_text_hash"] = _hash_text(data.get("last_user_text", ""))

    except Exception:
        pass

    return sig


async def wait_until_user_prompt_appears(
    tab: "uc.Tab",
    provider: str,
    prompt: str,
    before_sig: dict[str, Any],
    timeout: float = 30.0,
) -> bool:
    """Wait until the prompt appears as the latest user message in the DOM.

    Uses a fuzzy match: checks if the last user message text starts with
    the first 40 chars of the prompt (to handle truncation/formatting).
    """
    prompt_prefix = prompt[:40].strip().lower()
    start_time = time.monotonic()

    while time.monotonic() - start_time < timeout:
        try:
            new_sig = await get_conversation_signature(tab, provider)
            # The user text hash should have changed
            if (
                new_sig.get("user_count", 0) > before_sig.get("user_count", 0)
                or new_sig["last_user_text_hash"]
                != before_sig["last_user_text_hash"]
            ):
                # Verify the new user message contains our prompt prefix
                js = _get_last_user_text_js(provider)
                if js:
                    last_user_text = await tab.evaluate(js)
                    if last_user_text and prompt_prefix in last_user_text.strip().lower():
                        return True
                    if isinstance(last_user_text, str) and last_user_text.strip():
                        log(
                            f"[{provider}] Accepting user-turn change without prompt match; "
                            f"last user text starts: {last_user_text.strip()[:60]!r}"
                        )
                # If we can't extract text but hash changed, accept it
                return True
        except Exception:
            pass
        await asyncio.sleep(0.5)

    return False


def _get_last_user_text_js(provider: str) -> str:
    """Return JS that extracts the last user message text for a provider."""
    js_map = {
        "deepseek": """
        (() => {
            const msgs = Array.from(document.querySelectorAll('div.ds-message'));
            const users = msgs.filter(m => !m.querySelector('.ds-assistant-message-main-content'));
            const last = users.length ? users[users.length - 1] : null;
            return last ? last.innerText.trim() : '';
        })()
        """,
        "zai": """
        (() => {
            const users = Array.from(document.querySelectorAll('div.chat-user, div.chat-human'));
            const last = users.length ? users[users.length - 1] : null;
            return last ? last.innerText.trim() : '';
        })()
        """,
        "chatgpt": """
        (() => {
            /*CHATGPT_TURNS*/
            const last = chatgptTurns().users.at(-1);
            return last ? last.innerText.trim() : '';
        })()
        """.replace("/*CHATGPT_TURNS*/", CHATGPT_TURNS_JS),
        "grok": """
        (() => {
            const msgs = Array.from(document.querySelectorAll('[data-testid="user-message"], [data-testid="userMessage"], [data-testid="grokPrompt"]'));
            const last = msgs.length ? msgs[msgs.length - 1] : null;
            return last ? last.innerText.trim() : '';
        })()
        """,
        "claude": """
        (() => {
            const msgs = Array.from(document.querySelectorAll('[data-testid="user-message"]'));
            const last = msgs.length ? msgs[msgs.length - 1] : null;
            return last ? last.innerText.trim() : '';
        })()
        """,
        "gemini": """
        (() => {
            const msgs = Array.from(document.querySelectorAll('.query-content, user-query, .query-container'));
            const last = msgs.length ? msgs[msgs.length - 1] : null;
            return last ? last.innerText.trim() : '';
        })()
        """,
        "kimi": """
            (() => {
                const msgs = Array.from(document.querySelectorAll('.segment.segment-user, .segment-user, .chat-message'));
                const users = msgs.filter(m => m.classList.contains('user') || m.classList.contains('segment-user') || m.querySelector('.user-content'));
                const last = users.length ? users[users.length - 1] : null;
                if (!last) return '';
                const content = last.querySelector('.segment-content, .user-content');
                return content ? content.innerText.trim() : last.innerText.trim();
            })()
        """,
        "qwen": """
        (() => {
            const users = Array.from(document.querySelectorAll('.qwen-chat-message-user'));
            const last = users.length ? users[users.length - 1] : null;
            const content = last ? last.querySelector('.user-message-content') : null;
            return content ? content.innerText.trim() : '';
        })()
        """,
        "smoke": """
            (() => {
                const users = Array.from(document.querySelectorAll('.user-turn'));
                const last = users.length ? users[users.length - 1] : null;
                return last ? last.innerText.trim() : '';
            })()
        """,
    }
    return js_map.get(provider, "")


async def wait_until_new_assistant_response(
    tab: "uc.Tab",
    provider: str,
    before_sig: dict[str, Any],
    timeout: float = 120.0,
    expected_marker: str | None = None,
) -> bool:
    """Wait until a NEW assistant response appears (different from before-state).

    A response is "new" when:
      - assistant_count increased, OR
      - last_assistant_text_hash changed
    """
    start_time = time.monotonic()
    deepseek_ax_attempts = 0

    while time.monotonic() - start_time < timeout:
        try:
            if expected_marker:
                marker_text = await extract_marker_bounded_response(
                    tab, expected_marker
                )
                if marker_text:
                    return True
            if provider == "deepseek":
                continued = await tab.evaluate("""
                (() => {
                    const visible = element => {
                        const rect = element.getBoundingClientRect();
                        const style = window.getComputedStyle(element);
                        return rect.width > 0 && rect.height > 0 &&
                            style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const controls = Array.from(document.querySelectorAll('[role="button"], button'));
                    const button = controls.find(element =>
                        visible(element) && (element.innerText || '').trim().toLowerCase() === 'continue'
                    );
                    if (!button) return false;
                    button.click();
                    return true;
                })()
                """)
                if continued:
                    log("[deepseek] Continued a truncated response before its final marker.")
            new_sig = await get_conversation_signature(tab, provider)
            if (new_sig["assistant_count"] > before_sig["assistant_count"] or
                    (new_sig["last_assistant_text_hash"] != before_sig["last_assistant_text_hash"] and
                     new_sig["last_assistant_text_hash"] != "")):
                return True
            if provider == "deepseek":
                title_changed = await tab.evaluate(
                    "document.title && document.title !== 'DeepSeek'"
                )
                final_actions_added = (
                    new_sig.get("final_action_count", 0)
                    > before_sig.get("final_action_count", 0)
                )
                if title_changed or final_actions_added:
                    return True
                elapsed = time.monotonic() - start_time
                if (
                    expected_marker
                    and deepseek_ax_attempts < 3
                    and elapsed >= 8.0 + (deepseek_ax_attempts * 15.0)
                ):
                    deepseek_ax_attempts += 1
                    accessibility_text = await extract_accessibility_response(
                        tab, expected_marker, provider
                    )
                    if accessibility_text:
                        return True
        except Exception:
            pass
        await asyncio.sleep(0.8)

    return False


async def dismiss_safe_interruptions(tab: "uc.Tab", rule: dict | None = None) -> int:
    """Dismiss non-auth overlays using conservative, reversible controls only.

    Login, account verification, CAPTCHA, and security dialogs are intentionally
    left for the user.  The pass is safe to repeat while a response is running.
    """
    dismissed = 0
    try:
        raw = await tab.evaluate("""
        JSON.stringify((() => {
            const visible = el => {
                if (!el) return false;
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 &&
                    style.display !== 'none' && style.visibility !== 'hidden';
            };
            const blocked = /sign in|log in|login|verify|verification|captcha|choose an account|two-factor|security check/i;
            const safeLabels = new Set([
                'close', 'dismiss', 'not now', 'maybe later', 'no thanks',
                'got it', 'skip', 'accept all', 'accept cookies'
            ]);
            const roots = Array.from(document.querySelectorAll(
                '[role="dialog"], [aria-modal="true"], .modal, .ant-modal, .el-dialog, div.dialog-container, [class*="cookie" i], [id*="cookie" i]'
            )).filter(visible);
            let count = 0;
            for (const root of roots) {
                if (blocked.test(root.innerText || '')) continue;
                const controls = Array.from(root.querySelectorAll('button, [role="button"]')).filter(visible);
                const target = controls.find(control => {
                    const aria = (control.getAttribute('aria-label') || '').trim().toLowerCase();
                    const title = (control.getAttribute('title') || '').trim().toLowerCase();
                    const text = (control.innerText || '').trim().toLowerCase();
                    return safeLabels.has(aria) || safeLabels.has(title) || safeLabels.has(text) ||
                        /(^|[-_ ])close([-_ ]|$)/i.test(control.getAttribute('data-testid') || '');
                });
                if (target) {
                    target.click();
                    count += 1;
                }
                if (count >= 3) break;
            }
            return count;
        })())
        """)
        dismissed += int(json.loads(raw) if isinstance(raw, str) else (raw or 0))
    except Exception:
        pass

    dismiss_js = (rule or {}).get("dismiss_js")
    if dismiss_js:
        try:
            await tab.evaluate(dismiss_js)
        except Exception:
            pass
    if dismissed:
        log(f"Dismissed {dismissed} safe page interruption(s).")
    return dismissed


async def get_response_activity(tab: "uc.Tab", provider: str) -> dict[str, Any]:
    """Return active-generation and positive final-action signals for a provider."""
    try:
        raw = await tab.evaluate(f"""
        JSON.stringify((() => {{
            const provider = {json.dumps(provider)};
            const visible = el => {{
                if (!el) return false;
                const rect = el.getBoundingClientRect();
                const style = window.getComputedStyle(el);
                return rect.width > 0 && rect.height > 0 &&
                    style.display !== 'none' && style.visibility !== 'hidden';
            }};
            const anyVisible = selector => Array.from(document.querySelectorAll(selector)).some(visible);
            const buttons = Array.from(document.querySelectorAll('button, [role="button"]')).filter(visible);
            const stopVisible = buttons.some(button => {{
                const label = `${{button.getAttribute('aria-label') || ''}} ${{button.innerText || ''}}`.trim().toLowerCase();
                return label === 'stop' || label.includes('stop generating') ||
                    label.includes('stop answering') || label.includes('stop streaming') ||
                    label.includes('cancel generation');
            }});
            let active = stopVisible;
            let finalSignal = false;

            if (provider === 'chatgpt') {{
                {CHATGPT_TURNS_JS}
                const last = chatgptTurns().assistants.at(-1);
                active = active || anyVisible('[data-testid="stop-button"]');
                finalSignal = chatgptFinalSignal(last, visible);
                const continueGenerating = buttons.some(button => /continue generating/i.test(`${{button.getAttribute('aria-label') || ''}} ${{button.innerText || ''}}`));
                active = active || continueGenerating;
            }} else if (provider === 'claude') {{
                active = active || anyVisible('[data-is-streaming="true"]');
                finalSignal = anyVisible('button[data-testid="action-bar-copy"][aria-label="Copy"]:not([tabindex="-1"])');
            }} else if (provider === 'gemini') {{
                const responses = Array.from(document.querySelectorAll('model-response'));
                const last = responses.at(-1);
                active = active || (!!last && Array.from(last.querySelectorAll('thinking-overlay')).some(visible));
                finalSignal = !!last && Array.from(last.querySelectorAll('copy-button button[aria-label="Copy"], [data-test-id="copy-button"] button')).some(visible);
            }} else if (provider === 'grok') {{
                active = active || anyVisible('[data-is-streaming="true"], .streaming, .generating');
                const last = document.querySelector('#last-reply-container');
                finalSignal = !!last && Array.from(last.querySelectorAll('button[aria-label="Copy"]')).some(visible);
            }} else if (provider === 'deepseek') {{
                const continueVisible = buttons.some(button =>
                    (button.innerText || '').trim().toLowerCase() === 'continue'
                );
                active = active || continueVisible || anyVisible('.ds-message-stop, .ds-stop-button');
                const messages = Array.from(document.querySelectorAll('div.ds-message'));
                const last = messages.filter(message => message.querySelector('.ds-assistant-message-main-content')).at(-1);
                finalSignal = !continueVisible && !!last && Array.from((last.parentElement || last).querySelectorAll('div[role="button"].ds-button--iconLabelTertiary')).some(visible);
                if (!finalSignal && !continueVisible) {{
                    const visibleActions = Array.from(document.querySelectorAll(
                        'div[role="button"].ds-button--iconLabelTertiary'
                    )).filter(visible);
                    finalSignal = visibleActions.length >= 5;
                }}
            }} else if (provider === 'kimi') {{
                active = active || anyVisible('.segment-assistant .loading, .segment-assistant [data-is-streaming="true"]');
                const messages = Array.from(document.querySelectorAll('.segment.segment-assistant, .segment-assistant'));
                const last = messages.at(-1);
                finalSignal = !!last && Array.from(last.querySelectorAll('.segment-assistant-actions-content .icon-button, svg[name="Copy"]')).some(visible);
            }} else if (provider === 'zai') {{
                const thinking = buttons.some(button => /skip thinking/i.test(
                    `${{button.getAttribute('aria-label') || ''}} ${{button.innerText || ''}}`
                ));
                active = active || thinking || anyVisible(
                    '[data-is-streaming="true"], .streaming, .generating, .loading, .shimmer'
                );
                const messages = Array.from(document.querySelectorAll('div[id^="message-"]'))
                    .filter(message => message.querySelector('div.chat-assistant'));
                const lastMessage = messages.at(-1);
                const last = lastMessage?.querySelector('div.chat-assistant');
                const lastText = (last?.innerText || '').trim();
                finalSignal = !active && !!last && lastText.length > 0 &&
                    !/^thinking\\.{0,3}\\s*skip$/i.test(lastText) &&
                    Array.from(lastMessage.querySelectorAll('button.copy-response-button')).some(visible);
            }} else if (provider === 'qwen') {{
                const assistants = Array.from(document.querySelectorAll('.qwen-chat-message-assistant'));
                const last = assistants.at(-1);
                active = active || (!!last && Array.from(last.querySelectorAll(
                    '.ant-btn-loading, [data-is-streaming="true"], .streaming, .generating'
                )).some(visible));
                finalSignal = !!last && Array.from(last.querySelectorAll(
                    '.response-message-footer [aria-label="Copy"], button.copy-response-button, [aria-label*="复制"]'
                )).some(visible);
                if (!finalSignal && !!last) {{
                    finalSignal = Array.from(document.querySelectorAll(
                        'button[aria-label="Copy"], [aria-label*="复制"]'
                    )).some(visible);
                }}
            }}
            return {{ active, finalSignal }};
        }})())
        """)
        if raw:
            data = json.loads(raw) if isinstance(raw, str) else raw
            activity = {
                "active": bool(data.get("active", False)),
                "final_signal": bool(data.get("finalSignal", False)),
            }
            return activity
    except Exception as exc:
        log(f"[{provider}] Could not read generation activity: {exc}")
    return {"active": False, "final_signal": False}


async def get_accessibility_page_text(tab: "uc.Tab") -> tuple[str, list[str]]:
    """Read rendered text and control names when a site's DOM is virtualised."""
    try:
        async with asyncio.timeout(5.0):
            nodes = await tab.send(cdp.accessibility.get_full_ax_tree())
    except Exception:
        return "", []

    text_parts: list[str] = []
    controls: list[str] = []
    for node in nodes:
        role = str(getattr(getattr(node, "role", None), "value", "") or "")
        name = str(getattr(getattr(node, "name", None), "value", "") or "").strip()
        if not name:
            continue
        if role in ("StaticText", "heading"):
            if not text_parts or text_parts[-1] != name:
                text_parts.append(name)
        elif role in ("button", "textbox"):
            controls.append(name)
    return "\n".join(text_parts), controls


async def extract_accessibility_response(
    tab: "uc.Tab",
    expected_marker: str,
    provider: str,
) -> str:
    """Extract the rendered answer after the submitted prompt from the AX tree."""
    page_text, _ = await get_accessibility_page_text(tab)
    answer = answer_after_prompt(page_text, expected_marker)
    if provider == "deepseek":
        for trailer in ("\nMessage DeepSeek", "\nAI-generated, for reference only"):
            trailer_index = answer.find(trailer)
            if trailer_index >= 0:
                answer = answer[:trailer_index].rstrip()
    return answer


async def wait_until_response_finished(
    tab: "uc.Tab",
    provider: str,
    rule: dict | None = None,
    timeout: float = 120.0,
    expected_marker: str | None = None,
) -> bool:
    """Wait until the assistant response has finished streaming.

    Detects completion by checking that the last assistant message text
    is stable for several seconds and that provider-specific stop/streaming
    indicators are gone. This prevents copying partial answers while the model
    is still writing.
    """
    start_time = time.monotonic()
    last_dismiss_time = 0.0
    last_continue_time = 0.0
    qwen_final_signal_since: float | None = None
    tracker = ResponseCompletionTracker()

    while time.monotonic() - start_time < timeout:
        try:
            now = time.monotonic()
            current_text = await extract_response_text(tab, provider)
            if expected_marker and expected_marker not in current_text:
                marker_text = await extract_marker_bounded_response(
                    tab, expected_marker
                )
                if marker_text:
                    current_text = marker_text
            page_error = await get_provider_page_error_reason(tab, provider)
            if page_error:
                raise ProviderPageError(page_error)
            if now - last_dismiss_time > 3.0:
                await dismiss_safe_interruptions(tab, rule)
                last_dismiss_time = now

            if provider == "deepseek" and now - last_continue_time > 3.0:
                continued = await tab.evaluate("""
                (() => {
                    const visible = element => {
                        const rect = element.getBoundingClientRect();
                        const style = window.getComputedStyle(element);
                        return rect.width > 0 && rect.height > 0 &&
                            style.display !== 'none' && style.visibility !== 'hidden';
                    };
                    const controls = Array.from(document.querySelectorAll('[role="button"], button'));
                    const button = controls.find(element =>
                        visible(element) && (element.innerText || '').trim().toLowerCase() === 'continue'
                    );
                    if (!button) return false;
                    button.click();
                    return true;
                })()
                """)
                if continued:
                    log("[deepseek] Continued a truncated response.")
                    last_continue_time = now
                    tracker = ResponseCompletionTracker()
                    await asyncio.sleep(0.8)
                    continue

            marker_present = bool(
                expected_marker and expected_marker in current_text
            )
            if marker_present:
                log(f"[{provider}] Response finished with its completion marker.")
                return True
            activity = await get_response_activity(tab, provider)
            if (
                provider == "deepseek"
                and not current_text
                and activity["final_signal"]
                and expected_marker
            ):
                current_text = await extract_accessibility_response(
                    tab, expected_marker, provider
                )
            if (
                provider == "qwen"
                and not current_text
                and activity["final_signal"]
                and not activity["active"]
            ):
                if qwen_final_signal_since is None:
                    qwen_final_signal_since = now
                elif now - qwen_final_signal_since >= FINAL_SIGNAL_STABLE_SECONDS:
                    return True
            else:
                qwen_final_signal_since = None
            if tracker.observe(
                current_text,
                activity["active"],
                activity["final_signal"],
                now,
                allow_quiet_fallback=True,
            ):
                log(
                    f"[{provider}] Response finished successfully "
                    "(positive final response action, no active indicators)"
                )
                return True

        except ProviderPageError:
            raise
        except Exception as e:
            log(f"[{provider}] Error in wait_until_response_finished tick: {str(e)}")

        await asyncio.sleep(0.8)

    log(f"[{provider}] Wait timed out after {timeout}s without confirmed completion.")
    return False


# ---------------------------------------------------------------------------
# DIRECT DOM EXTRACTION for all providers
# ---------------------------------------------------------------------------

async def extract_response_text(tab: "uc.Tab", provider: str) -> str:
    """Extract the last assistant response text using direct DOM selectors.

    This is the PRIMARY extraction method for ALL providers.
    Clipboard/click is only used as a fallback.
    """
    try:
        if provider == "deepseek":
            text = await tab.evaluate("""
            (() => {
                const msgs = Array.from(document.querySelectorAll('div.ds-message'));
                const lastAssistant = msgs.filter(m =>
                    m.querySelector('.ds-assistant-message-main-content')
                ).pop();
                if (!lastAssistant) return '';
                const content = lastAssistant.querySelector('.ds-assistant-message-main-content');
                return content ? content.innerText.trim() : '';
            })()
            """)
            return text or ""

        elif provider == "zai":
            text = await tab.evaluate("""
            (() => {
                const assistants = Array.from(document.querySelectorAll('div.chat-assistant'));
                const last = assistants[assistants.length - 1];
                if (!last) return '';
                // The thinking chain (collapsed: just "Thought Process") renders
                // ahead of the answer inside the same message.
                let text = last.innerText.trim();
                for (const chain of last.querySelectorAll('.thinking-chain-container')) {
                    const chainText = (chain.innerText || '').trim();
                    if (chainText && text.startsWith(chainText)) {
                        text = text.slice(chainText.length).trim();
                    }
                }
                return text;
            })()
            """)
            return text or ""

        elif provider == "chatgpt":
            text = await tab.evaluate("""
            (() => {
                /*CHATGPT_TURNS*/
                const last = chatgptTurns().assistants.at(-1);
                if (!last) {
                    const markdowns = Array.from(document.querySelectorAll('.markdown'));
                    return markdowns.length ? markdowns[markdowns.length - 1].innerText.trim() : '';
                }
                return last.text.innerText.trim();
            })()
            """.replace("/*CHATGPT_TURNS*/", CHATGPT_TURNS_JS))
            return text or ""

        elif provider == "grok":
            text = await tab.evaluate("""
            (() => {
                const responses = Array.from(document.querySelectorAll('[data-testid="assistant-message"], [data-testid="grokResponse"], .response-content-markdown'));
                const last = responses.length ? responses[responses.length - 1] : null;
                if (!last) {
                    const container = document.querySelector('#last-reply-container');
                    return container ? container.innerText.trim() : '';
                }
                return last.innerText.trim();
            })()
            """)
            return text or ""

        elif provider == "claude":
            text = await tab.evaluate("""
            (() => {
                const msgs = Array.from(document.querySelectorAll('[data-testid="assistant-message"]'));
                const last = msgs.length ? msgs[msgs.length - 1] : null;
                if (!last) {
                    // Fallback: try streaming container
                    const streaming = document.querySelector('[data-is-streaming]');
                    return streaming ? streaming.innerText.trim() : '';
                }
                // Screen-reader headings ("Claude responded:") and the thinking
                // status row render ahead of the reply inside the same message.
                let text = last.innerText.trim();
                const prefixes = Array.from(last.querySelectorAll('.sr-only, [class*="group/status"]'))
                    .flatMap(el => [el.innerText, el.textContent])
                    .map(value => (value || '').trim())
                    .filter(Boolean);
                let stripped = true;
                while (stripped) {
                    stripped = false;
                    for (const prefix of prefixes) {
                        if (text.startsWith(prefix)) {
                            text = text.slice(prefix.length).trim();
                            stripped = true;
                        }
                    }
                }
                return text;
            })()
            """)
            return text or ""

        elif provider == "gemini":
            text = await tab.evaluate("""
            (() => {
                const responses = Array.from(document.querySelectorAll('model-response'));
                const last = responses.length ? responses[responses.length - 1] : null;
                const content = last ? last.querySelector('[id^="model-response-message-content"]') : null;
                if (content) return content.innerText.trim();
                const fallbacks = Array.from(document.querySelectorAll('.response-container'));
                const lastFallback = fallbacks.length ? fallbacks[fallbacks.length - 1] : null;
                return lastFallback ? lastFallback.innerText.trim() : '';
            })()
            """)
            return text if isinstance(text, str) else ""

        elif provider == "kimi":
            text = await tab.evaluate("""
            (() => {
                const assistants = Array.from(document.querySelectorAll('.segment.segment-assistant, .segment-assistant'));
                const last = assistants.length ? assistants[assistants.length - 1] : null;
                if (!last) return '';
                // Thinking models render their trace as a .markdown block inside
                // .thinking-container; only the answer blocks belong in the reply.
                const answers = Array.from(last.querySelectorAll('.markdown'))
                    .filter(block => !block.closest('.thinking-container, .toolcall-container'))
                    .map(block => block.innerText.trim())
                    .filter(Boolean);
                if (answers.length) return answers.join('\\n\\n');
                const content = last.querySelector('.segment-content, .segment-error, .markdown-container');
                return content ? content.innerText.trim() : last.innerText.trim();
            })()
            """)
            return text or ""

        elif provider == "qwen":
            text = await tab.evaluate("""
            (() => {
                const assistants = Array.from(document.querySelectorAll('.qwen-chat-message-assistant'));
                const last = assistants.length ? assistants[assistants.length - 1] : null;
                const content = last ? last.querySelector('.response-message-content') : null;
                return content ? content.innerText.trim() : '';
            })()
            """)
            return text or ""

    except Exception:
        pass

    return ""


PROMPT_MARKER_LABEL = "Required final transport line:"


def marker_bounded_answer(page_text: str, marker: str) -> str:
    """Return the answer that ends with the provider's own completion marker.

    The submitted prompt carries the same marker after PROMPT_MARKER_LABEL,
    and some providers render the user turn more than once. Only a marker
    without that label is the provider's; the answer starts after the last
    prompt copy before it. With no provider marker yet, nothing is returned,
    so an echoed prompt can never be mistaken for a finished answer.
    """
    positions = []
    index = page_text.find(marker)
    while index >= 0:
        positions.append(index)
        index = page_text.find(marker, index + len(marker))

    def is_prompt_copy(position: int) -> bool:
        return page_text[:position].rstrip().endswith(PROMPT_MARKER_LABEL)

    provider_markers = [position for position in positions if not is_prompt_copy(position)]
    if not provider_markers:
        return ""
    answer_end = provider_markers[-1]
    prompt_copies = [
        position for position in positions
        if is_prompt_copy(position) and position < answer_end
    ]
    if not prompt_copies:
        return ""
    answer = page_text[prompt_copies[-1] + len(marker):answer_end].strip()
    return answer


def answer_after_prompt(page_text: str, marker: str) -> str:
    """Return text after the last prompt copy of the marker, ending at the
    provider's own marker when one is present. Used where providers render
    their answer without repeating the marker (DeepSeek's accessibility tree).
    """
    prompt_end = -1
    index = page_text.find(marker)
    while index >= 0:
        if page_text[:index].rstrip().endswith(PROMPT_MARKER_LABEL):
            prompt_end = index + len(marker)
        index = page_text.find(marker, index + len(marker))
    if prompt_end < 0:
        return ""
    answer = page_text[prompt_end:]
    provider_marker = answer.find(marker)
    if provider_marker >= 0:
        answer = f"{answer[:provider_marker].strip()}\n{marker}"
    return answer.strip()


async def extract_marker_bounded_response(
    tab: "uc.Tab",
    marker: str,
) -> str:
    """Extract the answer between the prompt marker and final response marker."""
    try:
        body = await tab.evaluate("document.body?.innerText || ''")
    except Exception:
        return ""
    answer = marker_bounded_answer(body if isinstance(body, str) else "", marker)
    return f"{answer}\n{marker}" if answer else ""


async def extract_response_text_with_fallback(
    tab: "uc.Tab",
    provider: str,
    capture_rule: dict,
    prompt: str | None = None,
) -> tuple[str | None, str]:
    """Extract response text with direct DOM as primary, clipboard click as fallback.

    Returns (text, capture_method).
    """
    # PRIMARY: Direct DOM extraction
    direct_text = await extract_response_text(tab, provider)
    marker_match = re.search(r"PEGASUS_COMPLETE_[A-F0-9]+", prompt or "")
    expected_marker = marker_match.group(0) if marker_match else None
    if direct_text and (
        expected_marker is None or expected_marker in direct_text
    ):
        if provider == "chatgpt":
            log(f"[ChatGPT] Extracted via DOM (primary). Hash: {hashlib.sha256(direct_text.encode('utf-8', errors='replace')).hexdigest()[:16]}")
        return direct_text, "direct_dom"

    if expected_marker:
        marker_text = await extract_marker_bounded_response(tab, expected_marker)
        if marker_text:
            return marker_text, "marker_bounded_dom"

        if provider == "deepseek":
            accessibility_text = await extract_accessibility_response(
                tab, expected_marker, provider
            )
            if accessibility_text:
                return accessibility_text, "accessibility_tree"

    qwen_placeholder = (
        provider == "qwen" and
        direct_text.strip().lower() == "thought completed"
    )
    if direct_text and not qwen_placeholder:
        return direct_text, "direct_dom"

    # FALLBACK: Legacy click-based copy for providers where DOM extraction failed
    async with CLIPBOARD_LOCK:
        clipboard_text = await _clipboard_click_fallback(tab, capture_rule, prompt=prompt)
    if clipboard_text:
        if provider == "chatgpt":
            log(f"[ChatGPT] Extracted via clipboard (fallback). Hash: {hashlib.sha256(clipboard_text.encode('utf-8', errors='replace')).hexdigest()[:16]}")
        return clipboard_text, "clipboard_fallback"

    if provider == "chatgpt":
        log("[ChatGPT] Extraction failed completely (both DOM and clipboard fallback).")
    return None, "none"


def _set_clipboard(text: str) -> None:
    """Set the system clipboard content."""
    try:
        p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
        p.communicate(input=text.encode("utf-8"))
    except Exception:
        pass


async def _poll_and_verify_clipboard(
    pre_clipboard: str,
    prompt: str | None = None,
    timeout: float = 3.0,
    poll_interval: float = 0.2
) -> str | None:
    """Poll pbpaste in a retry loop to check for new valid clipboard content."""
    start_time = time.monotonic()
    pre_hash = hashlib.sha256(pre_clipboard.encode("utf-8", errors="replace")).hexdigest()[:16] if pre_clipboard else "empty"
    prompt_hash = hashlib.sha256(prompt.encode("utf-8", errors="replace")).hexdigest()[:16] if prompt else "empty"
    
    while time.monotonic() - start_time < timeout:
        text = read_clipboard()
        if text:
            text_stripped = text.strip()
            if text_stripped:
                # Check different from pre_clipboard and different from prompt
                is_diff_from_pre = (text_stripped != pre_clipboard.strip())
                is_diff_from_prompt = True
                if prompt:
                    is_diff_from_prompt = (text_stripped != prompt.strip())
                
                if is_diff_from_pre and is_diff_from_prompt:
                    after_hash = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]
                    log(f"Clipboard verification succeeded. pre_hash: {pre_hash}, after_hash: {after_hash}, prompt_hash: {prompt_hash}")
                    return text
        await asyncio.sleep(poll_interval)
    
    text = read_clipboard()
    after_hash = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16] if text else "empty"
    log(f"Clipboard verification failed/timed out. pre_hash: {pre_hash}, current_hash: {after_hash}, prompt_hash: {prompt_hash}")
    return None


async def _clipboard_click_fallback(tab: "uc.Tab", capture_rule: dict, prompt: str | None = None) -> str | None:
    """Legacy clipboard-based click extraction as a last resort."""
    # Clear clipboard first
    try:
        p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
        p.communicate(input=b"")
    except Exception:
        pass

    try:
        await scroll_to_bottom(tab)
        await asyncio.sleep(0.8)
    except Exception:
        pass

    capture_js = capture_rule.get("primary_js") or capture_rule.get("primary")

    # Try primary JS click
    if capture_js:
        try:
            pre_clipboard = read_clipboard()
            await tab.evaluate(capture_js)
            text = await _poll_and_verify_clipboard(pre_clipboard, prompt)
            if text:
                return text
        except Exception:
            pass

    # Try selector hover and click
    copy_selectors = get_selectors(capture_rule)
    if copy_selectors:
        copy_el = None
        for selector in copy_selectors:
            try:
                pre_clipboard = read_clipboard()
                clicked = await tab.evaluate(f"""
                (() => {{
                    const buttons = Array.from(document.querySelectorAll({selector!r}));
                    const visible = buttons.filter(button => {{
                        const rect = button.getBoundingClientRect();
                        const style = window.getComputedStyle(button);
                        return rect.width > 0 && rect.height > 0 && style.display !== 'none' && style.visibility !== 'hidden';
                    }});
                    const button = visible.length ? visible[visible.length - 1] : buttons[buttons.length - 1];
                    if (!button) return false;
                    button.scrollIntoView({{ block: 'center', inline: 'nearest' }});
                    button.click();
                    return true;
                }})()
                """)
                if clicked:
                    text = await _poll_and_verify_clipboard(pre_clipboard, prompt)
                    if text:
                        return text
            except Exception:
                pass

        copy_el = await wait_for_last_element(tab, copy_selectors, timeout=12)
        if copy_el:
            try:
                pre_clipboard = read_clipboard()
                await copy_el.scroll_into_view()
                await asyncio.sleep(0.4)
                await copy_el.mouse_move()
                await asyncio.sleep(0.3)
                await copy_el.click()
                text = await _poll_and_verify_clipboard(pre_clipboard, prompt)
                if text:
                    return text
            except Exception:
                pass

    # Fallback JS click on selector directly
    for sel in copy_selectors:
        try:
            pre_clipboard = read_clipboard()
            await tab.evaluate(f"document.querySelector('{sel}')?.click()")
            text = await _poll_and_verify_clipboard(pre_clipboard, prompt)
            if text:
                return text
        except Exception:
            pass

    # Try extract_text_js DOM scraper
    extract_text_js = capture_rule.get("extract_text_js")
    if extract_text_js:
        try:
            extracted_text = await tab.evaluate(extract_text_js)
            if extracted_text and extracted_text.strip():
                _set_clipboard(extracted_text)
                return extracted_text
        except Exception:
            pass

    return None


# ---------------------------------------------------------------------------
# LEGACY HELPERS (kept for wait_for_response / probe commands)
# ---------------------------------------------------------------------------

async def wait_for_text_stable(tab: "uc.Tab", timeout: float = 300.0):
    await tab.evaluate(f"""
    new Promise(resolve => {{
        let lastText = '';
        let unchangedCount = 0;
        let checkInterval = setInterval(() => {{
            let text = document.body.innerText;
            if (text === lastText) {{
                unchangedCount++;
                if (unchangedCount >= 4) {{ // 2 seconds stable
                    clearInterval(checkInterval);
                    resolve(true);
                }}
            }} else {{
                lastText = text;
                unchangedCount = 0;
            }}
        }}, 500);
        setTimeout(() => {{ clearInterval(checkInterval); resolve(true); }}, {timeout * 1000});
    }})
    """)


async def wait_for_generation_complete(tab: "uc.Tab", rule: dict, initial_count: int, initial_container_count: int = 0, timeout: float = 60.0) -> bool:
    if initial_count == -1:
        provider = rule.get("provider", "")
        return await wait_until_response_finished(tab, provider, rule=rule, timeout=timeout)

    start_time = time.monotonic()
    capture_rule = rule.get("capture") or rule.get("copy") or {}
    copy_selectors = get_selectors(capture_rule)
    container_selector = capture_rule.get("container")
    copy_js = capture_rule.get("copy_js")

    # Wait until count increases
    while time.monotonic() - start_time < timeout:
        current_count = await count_elements(tab, copy_selectors)
        current_container_count = 0
        if container_selector:
            current_container_count = await count_elements(tab, [container_selector])

        if current_count > initial_count or (container_selector and current_container_count > initial_container_count):
            if capture_rule.get("copy_indicates_completion"):
                return True
            await wait_for_text_stable(tab)
            return True

        # Also try JS probe if provided
        if copy_js:
            try:
                check_js = copy_js.replace(".click()", "")
                exists = await tab.evaluate(f"!!({check_js})")
                if exists and not copy_selectors:
                    await wait_for_text_stable(tab)
                    return True
            except Exception:
                pass

        await asyncio.sleep(1.0)

    return False


# ---------------------------------------------------------------------------
# MAIN AUTOMATION FLOW
# ---------------------------------------------------------------------------

RUNS_DIR = Path(tempfile.gettempdir()) / "Pegasus" / "Runs"

def get_session_file(session_id: str) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return RUNS_DIR / f"{session_id}.json"

def get_session_events_file(session_id: str) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return RUNS_DIR / f"{session_id}.events.jsonl"

def get_session_cancel_file(session_id: str) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return RUNS_DIR / f"{session_id}.cancel"

def load_session_state(session_id: str) -> dict[str, Any] | None:
    path = get_session_file(session_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None

def save_session_state(session_id: str, state: dict[str, Any]) -> None:
    path = get_session_file(session_id)
    try:
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except Exception:
        pass

def emit_session_event(session_id: str, event: dict[str, Any]) -> None:
    try:
        path = get_session_events_file(session_id)
        payload = dict(event)
        payload["sessionId"] = session_id
        payload.setdefault("timestamp", time.time())
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:
        pass


def sanitize_fixture_text(text: str) -> str:
    text = re.sub(
        r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
        "[REDACTED_EMAIL]",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
    text = re.sub(
        r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\b",
        "[REDACTED_TOKEN]",
        text,
    )
    return text


async def capture_failure_fixture(
    tab: Any | None,
    provider: str,
    session_id: str,
    rule: dict[str, Any] | None,
    state: dict[str, Any],
) -> None:
    fixture_dir = (
        Path(tempfile.gettempdir())
        / "Pegasus"
        / "Fixtures"
        / session_id
        / provider
    )
    try:
        fixture_dir.mkdir(parents=True, exist_ok=True)
        selectors: list[str] = []
        for section_name in ("input", "send", "response", "capture", "copy"):
            selectors.extend(get_selectors((rule or {}).get(section_name)))
        selectors.extend([
            "[data-message-author-role='assistant']",
            "[data-is-streaming='true']",
            "[aria-busy='true']",
            "button",
        ])
        selectors = list(dict.fromkeys(selectors))

        probe: dict[str, Any] = {
            "provider": provider,
            "reason": state.get("reason"),
            "status": state.get("status"),
            "selectors": [],
            "activeGeneration": False,
            "finalResponse": False,
        }
        if tab is not None:
            probe_raw = await asyncio.wait_for(tab.evaluate(f"""
                JSON.stringify((() => {{
                    const selectors = {json.dumps(selectors)};
                    const visible = el => !!el && !!(
                        el.offsetWidth || el.offsetHeight || el.getClientRects().length
                    );
                    return {{
                        url: location.href,
                        title: document.title,
                        bodyTextLength: (document.body?.innerText || '').length,
                        selectors: selectors.map(selector => {{
                            const elements = Array.from(document.querySelectorAll(selector));
                            return {{
                                selector,
                                matchCount: elements.length,
                                visibleCount: elements.filter(visible).length,
                                enabledCount: elements.filter(el => !el.disabled).length,
                                extractedTextLength: elements.reduce(
                                    (length, el) => length + (
                                        el.innerText || el.value || el.textContent || ''
                                    ).length,
                                    0
                                )
                            }};
                        }})
                    }};
                }})())
            """), timeout=4.0)
            if isinstance(probe_raw, str):
                probe.update(json.loads(probe_raw))
            activity = await asyncio.wait_for(
                get_response_activity(tab, provider),
                timeout=4.0,
            )
            probe["activeGeneration"] = activity["active"]
            probe["finalResponse"] = activity["final_signal"]
            html = await asyncio.wait_for(
                tab.evaluate("document.documentElement.outerHTML"),
                timeout=4.0,
            )
            if isinstance(html, str):
                (fixture_dir / "outer.html").write_text(
                    sanitize_fixture_text(html),
                    encoding="utf-8",
                )
            try:
                await asyncio.wait_for(
                    tab.save_screenshot(fixture_dir / "screenshot.png"),
                    timeout=5.0,
                )
            except Exception as exc:
                (fixture_dir / "screenshot_error.txt").write_text(
                    str(exc),
                    encoding="utf-8",
                )

        (fixture_dir / "selector_state_probe.json").write_text(
            json.dumps(probe, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        (fixture_dir / "extracted_result.json").write_text(
            json.dumps(state, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        events_file = get_session_events_file(session_id)
        if events_file.exists():
            shutil.copyfile(events_file, fixture_dir / "timeline.jsonl")
        log_tail = ""
        if LOG_FILE.exists():
            with LOG_FILE.open("rb") as handle:
                handle.seek(max(0, LOG_FILE.stat().st_size - 256 * 1024))
                log_tail = handle.read().decode("utf-8", errors="replace")
        (fixture_dir / "worker_stderr.log").write_text(
            sanitize_fixture_text(
                f"provider={provider} status={state.get('status')} "
                f"reason={state.get('reason')}\n{log_tail}"
            ),
            encoding="utf-8",
        )
    except Exception as exc:
        log(f"Failed to capture sanitised fixture for {provider}: {exc}")


def session_error_result(command: AutomationCommand, reason: str, error: str | None = None) -> dict[str, Any]:
    session_id = command.sessionId or "default_session"
    browser_mode = normalize_browser_mode(command.browserMode)
    providers = command.providers or ([command.provider] if command.provider else [])
    provider_payload: dict[str, Any] = {}
    for provider in providers:
        provider_payload[provider] = {
            "ok": False,
            "provider": provider,
            "status": "error",
            "reason": reason,
            "error": error or reason,
            "browserMode": browser_mode,
        }
    return {
        "ok": False,
        "status": "failed",
        "sessionId": session_id,
        "browserMode": browser_mode,
        "providers": provider_payload,
    }

def session_stopped_result(command: AutomationCommand) -> dict[str, Any]:
    session_id = command.sessionId or "default_session"
    browser_mode = normalize_browser_mode(command.browserMode)
    providers = command.providers or ([command.provider] if command.provider else [])
    provider_payload = {
        provider: {
            "ok": False,
            "provider": provider,
            "status": "stopped",
            "reason": "user_stopped",
            "error": "Stopped by user.",
            "browserMode": browser_mode,
        }
        for provider in providers
    }
    return {
        "ok": False,
        "status": "stopped",
        "sessionId": session_id,
        "browserMode": browser_mode,
        "providers": provider_payload,
    }

async def _legacy_handle_prompt_session(command: AutomationCommand) -> dict[str, Any]:
    # Kept temporarily for source-history readability; all callers use the
    # unified concurrent implementation below.
    return await handle_prompt_session(command)

    session_id = command.sessionId or "default_session"
    log(f"--- START SESSION: {session_id} (Command: {command.command}) ---")
    
    # 1. Load or initialize state
    state = load_session_state(session_id)
    if not state or command.command == "run_prompt_session":
        log(f"Initializing new session state for {session_id}")
        state = {
            "sessionId": session_id,
            "promptNodeId": command.promptNodeId or "",
            "prompt": command.prompt or "",
            "providers": command.providers or ([command.provider] if command.provider else []),
            "phase": "preflight",
            "provider_states": {}
        }
    else:
        log(f"Resuming existing session state from file (Phase: {state.get('phase')})")
    
    providers = state.get("providers", [])
    prompt = state.get("prompt", "")
    provider_states = state.get("provider_states", {})
    
    log(f"Providers in this session: {providers}")
    
    # Ensure all providers have a state
    for p in providers:
        if p not in provider_states:
            provider_states[p] = {
                "provider": p,
                "status": "pending",
                "ok": False,
                "text": None,
                "reason": None
            }

    try:
        browser = await get_browser()
    except Exception as e:
        log(f"Failed to start/connect to browser: {str(e)}")
        return session_error_result(
            command,
            reason=f"failed_to_start_browser: {str(e)}",
            error=str(e),
        )

    # ---------------- PHASE 1: PREFLIGHT (LOGIN & INPUT CHECK) ----------------
    if state["phase"] == "preflight":
        log("Entering Phase 1: Preflight")
        # Check login/input sequentially
        async with FileLock("nodriver_session_preflight", timeout=90.0):
            for p in providers:
                # If already marked ready, skip preflight
                if provider_states[p].get("status") == "ready":
                    log(f"Provider {p} already ready. Skipping preflight.")
                    continue
                    
                log(f"Running preflight for provider: {p}")
                rule = load_rule(p)
                if not rule:
                    log(f"Error: Rule not found for provider {p}")
                    provider_states[p]["status"] = "error"
                    provider_states[p]["reason"] = "rule_not_found"
                    continue
                    
                url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(p)
                try:
                    tab = await open_provider_tab(browser, url, clean_stale_thread=True)
                    log(f"Tab acquired for {p}.")
                    await wait_for_page_ready(tab, timeout=15.0)
                    dismissed = await dismiss_safe_interruptions(tab, rule)
                    if dismissed:
                        emit_session_event(session_id, {
                            "kind": "popup_dismissed",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                    
                    # Verify input box exists
                    input_selectors = get_selectors(rule.get("input"))
                    log(f"Checking for input box using selectors: {input_selectors}")
                    input_el = await find_composer(tab, input_selectors, timeout=8)
                    if input_el:
                        log(f"Input box found for {p}. Status set to ready.")
                        provider_states[p]["status"] = "ready"
                        provider_states[p]["active_tab_url"] = tab.url
                    else:
                        log(f"Input box NOT found for {p}. Analyzing page for login markers...")
                        # Check login page
                        current_url = tab.url.lower()
                        page_text = await tab.evaluate("document.body.innerText")
                        page_text_lower = page_text.lower() if page_text else ""
                        login_keywords = ["log in", "sign in", "sign up", "welcome back", "login", "create account", "get started", "enter your email"]
                        is_login = any(kw in current_url for kw in ["login", "signin", "signup", "auth", "welcome"]) or \
                                   (any(kw in page_text_lower for kw in login_keywords) and len(page_text_lower) < 20000)
                        
                        if is_login:
                            log(f"Detected login page for {p} (URL: {current_url}). Status: login_required.")
                            provider_states[p]["status"] = "login_required"
                            provider_states[p]["reason"] = "login_required"
                            provider_states[p]["error"] = f"Login Required: Please log in to {p.capitalize()} in the browser window, then click Retry."
                        else:
                            log(f"Not a login page, but input box is missing. Status: error.")
                            provider_states[p]["status"] = "error"
                            provider_states[p]["reason"] = "input_textbox_not_found"
                except Exception as e:
                    log(f"Preflight check failed for {p} with exception: {str(e)}")
                    provider_states[p]["status"] = "error"
                    provider_states[p]["reason"] = str(e)

        # If any needs login, save state and return login_required
        login_required_providers = [p for p in providers if provider_states[p].get("status") == "login_required"]
        if login_required_providers:
            log(f"Login required for providers: {login_required_providers}. Pausing session.")
            state["phase"] = "preflight"
            save_session_state(session_id, state)
            return {
                "ok": False,
                "status": "login_required",
                "sessionId": session_id,
                "providers": provider_states,
                "message": f"Login required for: {', '.join(login_required_providers)}"
            }
            
        # Move to sending phase if all preflights cleared/ready
        log("All provider preflights successfully cleared. Transitioning to Phase 2: Sending.")
        state["phase"] = "sending"
        save_session_state(session_id, state)

    # ---------------- LEGACY PHASE 2 ----------------
    if state["phase"] == "sending":
        log("Entering Phase 2: Sending")
        async with FileLock("nodriver_session_sending", timeout=90.0):
            for p in providers:
                # Skip if already submitted or errored/success
                status = provider_states[p].get("status")
                if status not in ("pending", "ready"):
                    log(f"Skipping send for {p} because status is: {status}")
                    continue
                    
                log(f"Initiating send for provider: {p}")
                rule = load_rule(p)
                url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(p)
                try:
                    tab = await open_provider_tab(browser, url, clean_stale_thread=True)
                    log(f"Tab acquired for sending to {p}.")
                    await wait_for_page_ready(tab, timeout=15.0)
                    dismissed = await dismiss_safe_interruptions(tab, rule)
                    if dismissed:
                        emit_session_event(session_id, {
                            "kind": "popup_dismissed",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                    emit_session_event(session_id, {
                        "kind": "tab_opened",
                        "provider": p,
                        "promptNodeId": session_id,
                    })
                    
                    input_selectors = get_selectors(rule.get("input"))
                    log(f"Locating input textbox using selectors: {input_selectors}")
                    input_el = await find_composer(tab, input_selectors, timeout=8)
                    if not input_el:
                        log(f"Error: Input textbox not found for {p}")
                        provider_states[p]["status"] = "error"
                        provider_states[p]["reason"] = "input_textbox_not_found"
                        continue
                        
                    # Capture before signature
                    before_sig = await get_conversation_signature(tab, p)
                    log(f"Captured beforeSig for {p}: {before_sig}")
                    provider_states[p]["before_sig"] = before_sig
                    
                    # Focus and insert prompt
                    log(f"Focusing and inserting prompt into {p}...")
                    provider_states[p]["prompt_insert_method"] = await insert_prompt_text(tab, input_el, prompt, p)

                    emit_session_event(session_id, {
                        "kind": "prompt_injected",
                        "provider": p,
                        "promptNodeId": session_id,
                    })
                        
                    # Click send
                    send_selectors = get_selectors(rule.get("send"))
                    prompt_submitted = False
                    
                    # Try 1: Click
                    log(f"Try 1: Clicking send button using selectors: {send_selectors}")
                    send_el = await wait_for_element(tab, send_selectors, timeout=3)
                    if send_el:
                        try:
                            sel_query = send_selectors[0].replace("'", "\\'")
                            is_disabled = await tab.evaluate(f"document.querySelector('{sel_query}')?.disabled")
                            log(f"Send button disabled state: {is_disabled}")
                            if not is_disabled:
                                await send_el.click()
                                log("Clicked send button. Verifying echo...")
                                for i in range(4):
                                    if await wait_until_user_prompt_appears(tab, p, prompt, before_sig, timeout=0.5):
                                        log("Prompt echo detected after click.")
                                        prompt_submitted = True
                                        break
                        except Exception as e:
                            log(f"Click attempt failed: {str(e)}")
                            
                    # Try 2: JS Click
                    if not prompt_submitted:
                        log("Try 2: Attempting JS click on send buttons...")
                        for sel in send_selectors:
                            try:
                                sel_query = sel.replace("'", "\\'")
                                await tab.evaluate(f"document.querySelector('{sel_query}')?.click()")
                                log(f"JS clicked selector: {sel}. Verifying echo...")
                                for _ in range(4):
                                    if await wait_until_user_prompt_appears(tab, p, prompt, before_sig, timeout=0.5):
                                        log("Prompt echo detected after JS click.")
                                        prompt_submitted = True
                                        break
                                if prompt_submitted:
                                    break
                            except Exception as e:
                                log(f"JS click on {sel} failed: {str(e)}")
                                
                    # Try 3: Enter
                    if not prompt_submitted:
                        log("Try 3: Pressing Enter key on input field...")
                        try:
                            await input_el.focus()
                            await input_el.send_keys("\n")
                            log("Sent Enter key. Verifying echo...")
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, p, prompt, before_sig, timeout=0.5):
                                    log("Prompt echo detected after Enter key.")
                                    prompt_submitted = True
                                    break
                        except Exception as e:
                            log(f"Enter keypress failed: {str(e)}")
                            
                    # Try 4: Keydown Enter
                    if not prompt_submitted:
                        log("Try 4: Dispatching Keydown Enter Event...")
                        try:
                            await input_el.focus()
                            await tab.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true}))")
                            log("Dispatched Keydown Enter Event. Verifying echo...")
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, p, prompt, before_sig, timeout=0.5):
                                    log("Prompt echo detected after Keydown Enter event.")
                                    prompt_submitted = True
                                    break
                        except Exception as e:
                            log(f"Keydown Enter dispatch failed: {str(e)}")
                            
                    # Verify prompt appeared (echo verification)
                    log("Running final 12s prompt echo verification...")
                    prompt_echo_verified = await wait_until_user_prompt_appears(tab, p, prompt, before_sig, timeout=12.0)
                    log(f"Prompt echo verified: {prompt_echo_verified}")
                    
                    # Capture after_send signature
                    after_send_sig = await get_conversation_signature(tab, p)
                    log(f"Captured after_send_sig for {p}: {after_send_sig}")
                    provider_states[p]["after_send_sig"] = after_send_sig
                    
                    if prompt_submitted or prompt_echo_verified:
                        emit_session_event(session_id, {
                            "kind": "prompt_sent",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                        log(f"Successfully submitted prompt to {p}.")
                        provider_states[p]["status"] = "submitted"
                        provider_states[p]["ok"] = True
                        provider_states[p]["active_tab_url"] = tab.url
                    else:
                        log(f"Failed to verify prompt submission for {p}.")
                        provider_states[p]["status"] = "error"
                        provider_states[p]["reason"] = "send_verification_failed"
                        provider_states[p]["error"] = "Failed to submit prompt (prompt echo not verified)."
                except Exception as e:
                    log(f"Exception during sending to {p}: {str(e)}")
                    provider_states[p]["status"] = "error"
                    provider_states[p]["reason"] = str(e)
                    
        log("Finished Phase 2: Sending. Transitioning to Phase 3: Harvesting.")
        state["phase"] = "harvesting"
        save_session_state(session_id, state)

    # ---------------- PHASE 3: CALM HARVEST SCHEDULER ----------------
    if state["phase"] == "harvesting":
        pending_harvest = [p for p in providers if provider_states[p].get("status") == "submitted"]
        log(f"Entering Phase 3: Harvesting. Pending providers: {pending_harvest}")
        
        start_harvest_time = time.monotonic()
        # Run harvest scheduler loop (max timeout 10 minutes total).
        # Long answers can legitimately take several minutes across all providers.
        while pending_harvest and (time.monotonic() - start_harvest_time < 600.0):
            elapsed = time.monotonic() - start_harvest_time
            log(f"Harvest loop tick. Elapsed: {elapsed:.1f}s. Pending: {pending_harvest}")
            for p in list(pending_harvest):
                rule = load_rule(p)
                url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(p)
                try:
                    log(f"Polling {p}... Reusing tab in background...")
                    tab = await open_provider_tab(
                        browser,
                        url,
                        clean_stale_thread=False,
                        preferred_url=provider_states[p].get("active_tab_url"),
                    )
                    await wait_for_page_ready(tab, timeout=10.0)
                    
                    # Check if new response appeared
                    before_sig = provider_states[p].get("before_sig", {})
                    log(f"Checking if assistant response appeared for {p}...")
                    new_response_appeared = await wait_until_new_assistant_response(tab, p, before_sig, timeout=4.0)
                    log(f"New response appeared for {p}: {new_response_appeared}")
                    
                    if new_response_appeared:
                        # Wait for streaming to finish (stable text)
                        log(f"Waiting for response text to stabilize (streaming complete) for {p}...")
                        emit_session_event(session_id, {
                            "kind": "response_detected",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                        emit_session_event(session_id, {
                            "kind": "waiting_for_completion",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                        completed = await wait_until_response_finished(tab, p, rule=rule, timeout=180.0)
                        if not completed:
                            log(f"Completion remains unconfirmed for {p}; leaving it pending for a later harvest pass.")
                            continue
                        emit_session_event(session_id, {
                            "kind": "completion_confirmed",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                        
                        # Extract response text
                        capture_rule = rule.get("capture") or rule.get("copy") or {}
                        log(f"Extracting text using rule: {capture_rule}")
                        emit_session_event(session_id, {
                            "kind": "capturing_response",
                            "provider": p,
                            "promptNodeId": session_id,
                        })
                        text, capture_method = await extract_response_text_with_fallback(tab, p, capture_rule, prompt=prompt)
                        log(f"Extracted response text length: {len(text) if text else 0} (Method: {capture_method})")
                        
                        # Verify the response is actually newer than after_send_sig
                        after_send_sig = provider_states[p].get("after_send_sig", {})
                        after_sig = await get_conversation_signature(tab, p)
                        text_hash = _hash_text(text or "")
                        before_turn_verified = (
                            after_sig["assistant_count"] > before_sig.get("assistant_count", 0) or
                            (
                                text_hash != before_sig.get("last_assistant_text_hash", "") and
                                text_hash != _hash_text("")
                            )
                        )
                        after_send_turn_verified = (
                            after_sig["assistant_count"] > after_send_sig.get("assistant_count", 0) or
                            (
                                after_sig["last_assistant_text_hash"] != after_send_sig.get("last_assistant_text_hash", "") and
                                after_sig["last_assistant_text_hash"] != ""
                            )
                        )
                        new_turn_verified = before_turn_verified or after_send_turn_verified
                        log(f"Verified new assistant turn for {p}: {new_turn_verified}")
                        
                        # Classify normal vs refusals
                        if text:
                            text_lower = text.lower()
                            is_refusal = any(kw in text_lower for kw in ["i am unable to", "i cannot fulfill this request", "sorry, i cannot", "as an ai"])
                            
                            is_ok = bool(text.strip())
                            
                            provider_states[p]["ok"] = is_ok
                            provider_states[p]["status"] = "success" if is_ok else "error"
                            provider_states[p]["text"] = text
                            provider_states[p]["captureMethod"] = capture_method
                            provider_states[p]["newTurnVerified"] = new_turn_verified
                            if is_refusal:
                                log(f"Detected refusal response for {p}.")
                                provider_states[p]["status"] = "completed_refusal"
                                
                            log(f"Successfully harvested {p}. Removing from pending.")
                            pending_harvest.remove(p)
                            save_session_state(session_id, state)
                except Exception as e:
                    log(f"Exception during harvest polling of {p}: {str(e)}")
            await asyncio.sleep(2.0)
            
        # Any remaining in pending_harvest are marked as failed/timeout
        for p in pending_harvest:
            log(f"Harvest timed out for provider: {p}")
            provider_states[p]["status"] = "error"
            provider_states[p]["reason"] = "harvest_timeout"
            provider_states[p]["error"] = "Timed out waiting for assistant response."
            provider_states[p]["ok"] = False
            
        log("Completed Phase 3: Harvesting. Saving final session state.")
        state["phase"] = "completed"
        save_session_state(session_id, state)

    return {
        "ok": all(provider_states[p].get("ok", False) for p in providers),
        "status": state["phase"],
        "sessionId": session_id,
        "providers": provider_states
    }


def record_timing(event: str, provider: str = "system") -> None:
    log(f"timing event={event} provider={provider} monotonic={time.monotonic():.6f}")


def ready_provider_ids(
    providers: list[str],
    provider_states: dict[str, dict[str, Any]],
) -> list[str]:
    return [
        provider
        for provider in providers
        if provider_states.get(provider, {}).get("status") == "ready"
    ]


def council_outcome(
    providers: list[str],
    provider_states: dict[str, dict[str, Any]],
) -> tuple[bool, str]:
    successful = [
        provider
        for provider in providers
        if provider_states.get(provider, {}).get("ok", False)
    ]
    if not successful:
        return False, "failed"
    if len(successful) == len(providers):
        return True, "completed"
    return True, "partial_success"


async def collect_provider_operations(
    providers: list[str],
    operation: Callable[[str], Awaitable[dict[str, Any]]],
    on_result: Callable[[str, dict[str, Any]], None] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Collect provider operations in completion order."""
    async def wrapped(provider: str) -> tuple[str, dict[str, Any]]:
        return provider, await operation(provider)

    tasks = [asyncio.create_task(wrapped(provider)) for provider in providers]
    results: list[tuple[str, dict[str, Any]]] = []
    try:
        for task in asyncio.as_completed(tasks):
            provider, provider_result = await task
            results.append((provider, provider_result))
            if on_result:
                on_result(provider, provider_result)
    finally:
        unfinished = [task for task in tasks if not task.done()]
        for task in unfinished:
            task.cancel()
        if unfinished:
            await asyncio.gather(*unfinished, return_exceptions=True)
    return results


async def preflight_provider(
    browser: "uc.Browser",
    provider: str,
    session_id: str,
    semaphore: asyncio.Semaphore,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    state: dict[str, Any] = {
        "provider": provider,
        "status": "pending",
        "ok": False,
        "text": None,
        "reason": None,
    }
    rule = load_rule(provider)
    if not rule:
        state.update(status="error", reason="rule_not_found", error="Provider rule not found.")
        return state, None

    url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(provider)
    if not url:
        state.update(status="error", reason="missing_provider_url", error="Provider URL not found.")
        return state, None

    record_timing("preflight_started", provider)
    tab = None
    try:
        async with semaphore:
            async with asyncio.timeout(PREFLIGHT_TIMEOUT):
                tab = await open_provider_tab(browser, url, clean_stale_thread=True)
                record_timing("preflight_tab_ready", provider)
                await wait_for_page_ready(tab, timeout=15.0)
                record_timing("preflight_page_loaded", provider)
                dismissed = await dismiss_safe_interruptions(tab, rule)
                if dismissed:
                    emit_session_event(session_id, {
                        "kind": "popup_dismissed",
                        "provider": provider,
                        "promptNodeId": session_id,
                    })
                input_timeout = (
                    15.0
                    if _browser_mode == CDP_HIDDEN_EXPERIMENTAL
                    else 20.0
                )
                input_el = await find_composer(
                    tab,
                    get_selectors(rule.get("input")),
                    timeout=EARLY_WAKE_AFTER_SECONDS,
                )
                if not input_el:
                    # Some SPAs defer hydration until a real activation even
                    # with focus emulation; one wake is cheaper than waiting
                    # out the full window.
                    log(f"[{provider}] Composer not ready after {EARLY_WAKE_AFTER_SECONDS:.0f}s; waking tab once.")
                    record_timing("preflight_early_wake", provider)
                    tab = await wake_tab(browser, tab)
                    input_el = await find_composer(
                        tab,
                        get_selectors(rule.get("input")),
                        timeout=max(input_timeout - EARLY_WAKE_AFTER_SECONDS, 5.0),
                    )

                if input_el:
                    provider_error = await get_provider_page_error_reason(
                        tab,
                        provider,
                    )
                    if provider_error:
                        state.update(
                            status="error",
                            reason=provider_error,
                            error=(
                                "Provider cannot accept a prompt in its "
                                "current account state."
                            ),
                        )
                        return state, None
                    record_timing("preflight_composer_found", provider)
                    await prepare_provider_composer(tab, provider)
                    input_el = await find_composer(
                        tab,
                        get_selectors(rule.get("input")),
                        timeout=5.0,
                    )
                    if not input_el:
                        raise RuntimeError("input_textbox_lost_after_provider_setup")
                    state.update(status="ready", active_tab_url=tab.url)
                    record_timing("preflight_ready", provider)
                    return state, {
                        "provider": provider,
                        "rule": rule,
                        "tab": tab,
                        "input": input_el,
                        "browser": browser,
                        "url": url,
                    }

                current_url = (tab.url or "").lower()
                page_text = await asyncio.wait_for(tab.evaluate("document.body.innerText"), timeout=3.0)
                page_text_lower = page_text.lower() if page_text else ""
                login_keywords = [
                    "log in", "sign in", "sign up", "welcome back",
                    "login", "create account", "enter your email",
                ]
                is_login = any(keyword in current_url for keyword in ["login", "signin", "signup", "auth"]) or (
                    any(keyword in page_text_lower for keyword in login_keywords) and
                    len(page_text_lower) < 20000
                )
                if is_login:
                    state.update(
                        status="login_required",
                        reason="login_required",
                        error=f"Login Required: Please log in to {provider.capitalize()} in the browser window, then click Retry.",
                    )
                else:
                    state.update(
                        status="error",
                        reason="input_textbox_not_found",
                        error="Provider input textbox was not found.",
                    )
    except TimeoutError:
        state.update(
            status="error",
            reason="preflight_timeout",
            error=(
                "Provider preflight exceeded "
                f"{PREFLIGHT_TIMEOUT:.0f} seconds."
            ),
        )
    except Exception as exc:
        state.update(status="error", reason=str(exc), error=str(exc))
    if tab is None:
        domain = url.split("//")[-1].split("/")[0]
        tab = next(
            (candidate for candidate in browser.tabs if domain in (candidate.url or "")),
            None,
        )
    await capture_failure_fixture(tab, provider, session_id, rule, state)
    return state, None


async def capture_submitted_provider(
    context: dict[str, Any],
    prompt: str,
    session_id: str,
    provider_states: dict[str, dict[str, Any]],
    submission_semaphore: asyncio.Semaphore,
) -> dict[str, Any]:
    provider = context["provider"]
    tab = context["tab"]
    rule = context["rule"]
    state = provider_states[provider]
    submission_prompt, expected_marker, strip_marker = completion_contract(
        prompt,
        session_id,
    )

    try:
        async with asyncio.timeout(None):
            async with submission_semaphore:
                submitted = await send_prompt_on_loaded_tab(
                    tab,
                    provider,
                    submission_prompt,
                    rule,
                    provider_states,
                    session_id,
                    input_el=context["input"],
                )
                if not submitted:
                    return state
                record_timing("prompt_submitted", provider)

            before_sig = state.get("before_sig", {})
            new_response_detected = False
            while not new_response_detected:
                new_response_detected = await wait_until_new_assistant_response(
                    tab,
                    provider,
                    before_sig,
                    timeout=RESPONSE_START_WAKE_SECONDS,
                    expected_marker=expected_marker,
                )
                if not new_response_detected:
                    page_error = await get_provider_page_error_reason(tab, provider)
                    if page_error:
                        raise ProviderPageError(page_error)
                    log(f"[{provider}] No new turn after {RESPONSE_START_WAKE_SECONDS:.0f}s; waking tab.")
                    record_timing("response_start_wake", provider)
                    tab = await wake_tab(context["browser"], tab)
                    await wait_for_page_ready(tab, timeout=10.0)

            record_timing("assistant_started", provider)
            emit_session_event(session_id, {
                "kind": "response_detected",
                "provider": provider,
                "promptNodeId": session_id,
            })
            emit_session_event(session_id, {
                "kind": "waiting_for_completion",
                "provider": provider,
                "promptNodeId": session_id,
            })

            completion_confirmed = False
            while not completion_confirmed:
                completion_confirmed = await wait_until_response_finished(
                    tab,
                    provider,
                    rule=rule,
                    timeout=60.0,
                    expected_marker=expected_marker,
                )
                if not completion_confirmed:
                    log(f"[{provider}] Still generating after another 60s; waking tab and continuing.")
                    record_timing("completion_wake", provider)
                    tab = await wake_tab(context["browser"], tab)
                    await wait_for_page_ready(tab, timeout=10.0)

            record_timing("completion_confirmed", provider)
            emit_session_event(session_id, {
                "kind": "completion_confirmed",
                "provider": provider,
                "promptNodeId": session_id,
            })
            emit_session_event(session_id, {
                "kind": "capturing_response",
                "provider": provider,
                "promptNodeId": session_id,
            })

            capture_rule = rule.get("capture") or rule.get("copy") or {}
            text, capture_method = await extract_response_text_with_fallback(
                tab, provider, capture_rule, prompt=submission_prompt
            )
            record_timing("response_extracted", provider)
            marker_verified = bool(text and expected_marker in text)
            if text and strip_marker:
                text = remove_completion_marker(text, expected_marker)
            extracted_prompt_echo = (
                bool(text)
                and " ".join(text.split()) == " ".join(submission_prompt.split())
            )
            after_sig = await get_conversation_signature(tab, provider)
            new_turn_verified = (
                after_sig["assistant_count"] > before_sig.get("assistant_count", 0) or
                (
                    after_sig["last_assistant_text_hash"] != before_sig.get("last_assistant_text_hash", "") and
                    after_sig["last_assistant_text_hash"] != ""
                ) or
                (
                    marker_verified and
                    capture_method in ("direct_dom", "marker_bounded_dom")
                ) or
                (
                    completion_confirmed and
                    capture_method == "accessibility_tree"
                )
            )

            if (
                not text
                or not new_turn_verified
                or extracted_prompt_echo
            ):
                if extracted_prompt_echo:
                    failure_reason = "extraction_matched_prompt"
                elif not text:
                    failure_reason = "extraction_failed_no_text"
                else:
                    failure_reason = "stale_response_detected"
                state.update(
                    ok=False,
                    status="error",
                    reason=failure_reason,
                    error=(
                        "Extracted text matched the submitted prompt."
                        if extracted_prompt_echo
                        else (
                            "No new final response could be verified."
                        )
                    ),
                    newTurnVerified=new_turn_verified,
                    captureMethod=capture_method,
                )
                return state

            state.update(
                ok=True,
                status="success",
                text=text,
                captureMethod=capture_method,
                promptEchoVerified=True,
                newTurnVerified=True,
                error=None,
                reason=None,
            )
            emit_session_event(session_id, {
                "kind": "response_captured",
                "provider": provider,
                "promptNodeId": session_id,
                "text": text,
                "captureMethod": capture_method,
                "newTurnVerified": True,
            })
            record_timing("result_emitted", provider)
            return state
    except ProviderPageError as exc:
        state.update(
            ok=False,
            status="error",
            reason=str(exc),
            error="Provider returned a terminal error instead of a response.",
        )
        return state
    except asyncio.CancelledError:
        state.update(
            ok=False,
            status="stopped",
            reason="user_stopped",
            error="Stopped by user.",
        )
        raise
    except Exception as exc:
        state.update(ok=False, status="error", reason=str(exc), error=str(exc))
        return state
    finally:
        if not state.get("ok", False) and state.get("reason") != "user_stopped":
            await capture_failure_fixture(tab, provider, session_id, rule, state)


async def _run_prompt_session(command: AutomationCommand) -> dict[str, Any]:
    """Run a session with concurrent preflight, submission, and independent capture."""
    session_id = command.sessionId or "default_session"
    existing = load_session_state(session_id) if command.command == "continue_prompt_session" else None
    providers = command.providers or (existing or {}).get("providers") or (
        [command.provider] if command.provider else []
    )
    prompt = command.prompt or (existing or {}).get("prompt") or ""
    browser_mode = normalize_browser_mode(command.browserMode)
    provider_states: dict[str, dict[str, Any]] = {}
    state = {
        "sessionId": session_id,
        "promptNodeId": command.promptNodeId or session_id,
        "prompt": prompt,
        "browserMode": browser_mode,
        "providers": providers,
        "phase": "preflight",
        "provider_states": provider_states,
    }

    if command.command == "run_prompt_session":
        get_session_events_file(session_id).unlink(missing_ok=True)

    record_timing("worker_received")
    try:
        browser = await get_browser(browser_mode=browser_mode)
    except Exception as exc:
        return session_error_result(command, f"failed_to_start_browser:{exc}", str(exc))
    record_timing("browser_connected")
    for provider in providers:
        emit_session_event(session_id, {
            "kind": "browser_connected",
            "provider": provider,
            "promptNodeId": command.promptNodeId or session_id,
            "browserMode": browser_mode,
        })

    preflight_semaphore = asyncio.Semaphore(PROVIDER_CONCURRENCY)
    submission_semaphore = asyncio.Semaphore(SUBMISSION_CONCURRENCY)
    preflight_failed: set[str] = set()

    async def run_preflight(provider: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
        provider_state, context = await preflight_provider(
            browser, provider, session_id, preflight_semaphore
        )
        if context is None and provider_state.get("reason") == "preflight_timeout":
            # A hung navigation is usually transient; one fresh attempt is far
            # cheaper than failing the provider for the whole session.
            log(f"[{provider}] Preflight timed out; retrying once.")
            record_timing("preflight_retry", provider)
            provider_state, context = await preflight_provider(
                browser, provider, session_id, preflight_semaphore
            )
        return provider_state, context

    async def run_provider(provider: str) -> dict[str, Any]:
        # Each provider moves from preflight straight to submission, so a slow
        # or failing provider never delays the ones that are already ready.
        provider_state, context = await run_preflight(provider)
        provider_states[provider] = provider_state
        provider_state["browserMode"] = browser_mode
        save_session_state(session_id, state)
        if context is None:
            preflight_failed.add(provider)
            return provider_state
        state["phase"] = "running"
        return await capture_submitted_provider(
            context,
            prompt,
            session_id,
            provider_states,
            submission_semaphore,
        )

    def provider_completed(provider: str, provider_state: dict[str, Any]) -> None:
        provider_states[provider] = provider_state
        provider_states[provider]["browserMode"] = browser_mode
        if not provider_state.get("ok", False):
            emit_session_event(session_id, {
                "kind": "provider_failed",
                "provider": provider,
                "promptNodeId": command.promptNodeId or session_id,
                "status": provider_state.get("status"),
                "reason": provider_state.get("reason"),
                "error": provider_state.get("error"),
                "browserMode": browser_mode,
            })
        save_session_state(session_id, state)

    await collect_provider_operations(providers, run_provider, on_result=provider_completed)

    state["phase"] = "completed"
    if providers and preflight_failed.issuperset(providers):
        state["ok"] = False
        save_session_state(session_id, state)
        status = "login_required" if any(
            provider_states[provider]["status"] == "login_required" for provider in providers
        ) else "preflight_failed"
        return {
            "ok": False,
            "status": status,
            "sessionId": session_id,
            "browserMode": browser_mode,
            "providers": provider_states,
        }

    state["ok"], final_status = council_outcome(providers, provider_states)
    save_session_state(session_id, state)
    return {
        "ok": state["ok"],
        "status": final_status,
        "sessionId": session_id,
        "browserMode": browser_mode,
        "providers": provider_states,
    }

async def handle_prompt_session(command: AutomationCommand) -> dict[str, Any]:
    """Run until providers finish or the app writes an explicit stop marker."""
    session_id = command.sessionId or "default_session"
    cancel_file = get_session_cancel_file(session_id)
    session_task = asyncio.create_task(_run_prompt_session(command))
    try:
        while not session_task.done():
            if cancel_file.exists():
                session_task.cancel()
                try:
                    await session_task
                except asyncio.CancelledError:
                    pass
                return session_stopped_result(command)
            await asyncio.sleep(0.25)
        return await session_task
    finally:
        cancel_file.unlink(missing_ok=True)


async def run_automation_flow(command: "AutomationCommand") -> dict[str, Any]:
    if command.command in ("run_prompt_session", "continue_prompt_session"):
        try:
            return await handle_prompt_session(command)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            return session_error_result(command, reason=str(exc), error=str(exc))
        
    rule = load_rule(command.provider)
    if not rule:
        return result(
            ok=False,
            provider=command.provider,
            status="manual_fallback_required",
            reason="provider_rule_not_found",
        )

    provider_url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(command.provider)
    if not provider_url:
        return result(
            ok=False,
            provider=command.provider,
            status="manual_fallback_required",
            reason="missing_provider_url",
        )

    provider_timeout = PROVIDER_TIMEOUTS.get(command.provider, 120.0)
    browser_mode = normalize_browser_mode(command.browserMode)

    try:
        browser = await get_browser(browser_mode=browser_mode)
        async with FileLock("nodriver_tab_navigation", timeout=90.0):
            tab = await open_provider_tab(browser, provider_url, clean_stale_thread=(command.command != "wait_for_response" and command.command != "copy_latest_response"))

            # Wait a moment for page load
            await wait_for_page_ready(tab, timeout=15.0)

            # Open Provider Command
            if command.command == "open_provider":
                input_selectors = get_selectors(rule.get("input"))
                input_el = await find_composer(tab, input_selectors, timeout=15)
                if not input_el:
                    is_login_page = False
                    try:
                        current_url = tab.url.lower()
                        page_text = await tab.evaluate("document.body.innerText")
                        page_text_lower = page_text.lower() if page_text else ""

                        login_keywords = ["log in", "sign in", "sign up", "welcome back", "login", "create account", "get started", "enter your email"]
                        if any(kw in current_url for kw in ["login", "signin", "signup", "auth", "welcome"]):
                            is_login_page = True
                        elif any(kw in page_text_lower for kw in login_keywords) and len(page_text_lower) < 20000:
                            is_login_page = True
                    except Exception:
                        pass

                    if is_login_page:
                        return result(
                            ok=False,
                            provider=command.provider,
                            status="login_required",
                            reason="login_required",
                            error=f"Login Required: Please log in to {command.provider.capitalize()} in the browser window, then click Retry.",
                        )
                    return result(ok=False, provider=command.provider, status="manual_fallback_required", reason="input_textbox_not_found")

                return result(ok=True, provider=command.provider, status="ready")

            # Paste Prompt / Submit Prompt Command
            if command.command in ("paste_prompt", "submit_prompt", "send_prompt_after_approval"):
                if not command.prompt:
                    return result(ok=False, provider=command.provider, status="manual_fallback_required", reason="missing_prompt")

                # Clear safe overlays before looking for the composer. Auth,
                # CAPTCHA, and verification dialogs are intentionally preserved.
                await dismiss_safe_interruptions(tab, rule)

                input_selectors = get_selectors(rule.get("input"))
                input_el = await find_composer(tab, input_selectors, timeout=15)
                if not input_el:
                    is_login_page = False
                    try:
                        current_url = tab.url.lower()
                        page_text = await tab.evaluate("document.body.innerText")
                        page_text_lower = page_text.lower() if page_text else ""

                        login_keywords = ["log in", "sign in", "sign up", "welcome back", "login", "create account", "get started", "enter your email"]
                        if any(kw in current_url for kw in ["login", "signin", "signup", "auth", "welcome"]):
                            is_login_page = True
                        elif any(kw in page_text_lower for kw in login_keywords) and len(page_text_lower) < 20000:
                            is_login_page = True
                    except Exception:
                        pass

                    if is_login_page:
                        return result(
                            ok=False,
                            provider=command.provider,
                            status="login_required",
                            reason="login_required",
                            error=f"Login Required: Please log in to {command.provider.capitalize()} in the browser window, then click Retry.",
                        )
                    return result(ok=False, provider=command.provider, status="manual_fallback_required", reason="input_textbox_not_found")

                # ---- STEP 1: Capture BEFORE state ----
                before_sig = await get_conversation_signature(tab, command.provider)

                await insert_prompt_text(tab, input_el, command.prompt, command.provider)

                # If user approval is required, we stop here and return success for pasting
                if command.requiresApproval:
                    return result(ok=True, provider=command.provider, status="pasted_waiting_approval")

                # Count copy buttons and containers BEFORE sending (legacy path)
                capture_rule = rule.get("capture") or rule.get("copy") or {}
                copy_selectors = get_selectors(capture_rule)
                container_selector = capture_rule.get("container")
                initial_count = await count_elements(tab, copy_selectors)
                initial_container_count = 0
                if container_selector:
                    initial_container_count = await count_elements(tab, [container_selector])

                # ---- STEP 2: Send the prompt ----
                send_selectors = get_selectors(rule.get("send"))
                prompt_submitted = False

                # Try 1: Click the send button (if found and enabled)
                send_el = await wait_for_element(tab, send_selectors, timeout=3)
                if send_el:
                    try:
                        # Safely check if disabled via evaluate
                        sel_query = send_selectors[0].replace("'", "\\'")
                        is_disabled = await tab.evaluate(f"document.querySelector('{sel_query}')?.disabled")
                        if not is_disabled:
                            await send_el.click()
                            # Verify if user signature hash changed or user prompt echoed quickly
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, command.provider, command.prompt, before_sig, timeout=0.5):
                                    prompt_submitted = True
                                    break
                    except Exception:
                        pass

                # Try 2: If not submitted yet, try JS click on the send button
                if not prompt_submitted:
                    for sel in send_selectors:
                        try:
                            sel_query = sel.replace("'", "\\'")
                            await tab.evaluate(f"document.querySelector('{sel_query}')?.click()")
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, command.provider, command.prompt, before_sig, timeout=0.5):
                                    prompt_submitted = True
                                    break
                            if prompt_submitted:
                                break
                        except Exception:
                            pass

                # Try 3: If not submitted yet, try pressing Enter key
                if not prompt_submitted:
                    input_selectors = get_selectors(rule.get("input"))
                    input_el = await find_composer(tab, input_selectors, timeout=2)
                    if input_el:
                        try:
                            await input_el.focus()
                            # Try typing an enter key into the editor/input box
                            await input_el.send_keys("\n")
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, command.provider, command.prompt, before_sig, timeout=0.5):
                                    prompt_submitted = True
                                    break
                        except Exception:
                            pass

                # Try 4: If not submitted yet, try JS KeyboardEvent dispatch
                if not prompt_submitted:
                    input_selectors = get_selectors(rule.get("input"))
                    input_el = await find_composer(tab, input_selectors, timeout=2)
                    if input_el:
                        try:
                            await input_el.focus()
                            await tab.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true}))")
                            for _ in range(4):
                                if await wait_until_user_prompt_appears(tab, command.provider, command.prompt, before_sig, timeout=0.5):
                                    prompt_submitted = True
                                    break
                        except Exception:
                            pass

                # Send-only flow: stop after the prompt is submitted.
                if command.command in ("submit_prompt", "send_prompt_after_approval"):
                    return result(
                        ok=prompt_submitted,
                        provider=command.provider,
                        status="submitted" if prompt_submitted else "submission_failed",
                        prompt_echo_verified=prompt_submitted,
                    )

                if command.command == "submit_prompt":
                    return result(ok=prompt_submitted, provider=command.provider, status="submitted" if prompt_submitted else "submission_failed")

                # ---- STEP 3: Verify the prompt appeared as latest user message ----
                prompt_echo_verified = await wait_until_user_prompt_appears(
                    tab, command.provider, command.prompt, before_sig, timeout=15.0
                )

                # ---- STEP 4: Wait for a NEW assistant response ----
                new_response_appeared = await wait_until_new_assistant_response(
                    tab, command.provider, before_sig, timeout=provider_timeout
                )

                # ---- STEP 5: Wait until streaming has finished ----
                if new_response_appeared:
                    completed = await wait_until_response_finished(
                        tab, command.provider, rule=rule, timeout=60.0
                    )
                    if not completed:
                        return result(
                            ok=False,
                            provider=command.provider,
                            status="manual_fallback_required",
                            reason="response_completion_unconfirmed",
                            prompt_echo_verified=prompt_echo_verified,
                        )
                else:
                    return result(
                        ok=False,
                        provider=command.provider,
                        status="manual_fallback_required",
                        reason="new_assistant_response_timeout",
                        prompt_echo_verified=prompt_echo_verified,
                    )

                # ---- STEP 6: Extract text using direct DOM selectors ----
                capture_rule = rule.get("capture") or rule.get("copy") or {}
                await scroll_to_bottom(tab)
                text, capture_method = await extract_response_text_with_fallback(
                    tab, command.provider, capture_rule, prompt=command.prompt
                )

                # ---- STEP 7: Verify the response is actually NEW ----
                after_sig = await get_conversation_signature(tab, command.provider)
                new_turn_verified = (
                    after_sig["assistant_count"] > before_sig["assistant_count"] or
                    (after_sig["last_assistant_text_hash"] != before_sig["last_assistant_text_hash"] and
                     after_sig["last_assistant_text_hash"] != "")
                )

                if not text:
                    return result(
                        ok=False,
                        provider=command.provider,
                        status="manual_fallback_required",
                        reason="extraction_failed_no_text",
                        prompt_echo_verified=prompt_echo_verified,
                        new_turn_verified=new_turn_verified,
                        capture_method=capture_method,
                    )

                # Success if we have meaningful text AND either echo OR new turn is verified
                is_ok = bool(text and text.strip()) and (prompt_echo_verified or new_turn_verified)

                return result(
                    ok=is_ok,
                    provider=command.provider,
                    status="captured" if is_ok else "stale_response_detected",
                    text=text,
                    capture_method=capture_method,
                    prompt_echo_verified=prompt_echo_verified,
                    new_turn_verified=new_turn_verified,
                )

            # Wait for Response & Copy Latest Command
            if command.command in ("wait_for_response", "copy_latest_response", "run_probe"):
                # If we didn't just paste, we assume any copy button is fine if count > -1
                completed = await wait_for_generation_complete(tab, rule, initial_count=-1, timeout=60.0)
                if not completed:
                    return result(ok=False, provider=command.provider, status="manual_fallback_required", reason="generation_timeout_or_copy_button_missing")

                capture_rule = rule.get("capture") or rule.get("copy") or {}
                await scroll_to_bottom(tab)
                text, capture_method = await extract_response_text_with_fallback(
                    tab, command.provider, capture_rule, prompt=getattr(command, "prompt", None)
                )
                if not text:
                    return result(ok=False, provider=command.provider, status="manual_fallback_required", reason="extraction_failed_no_text")

                if command.command == "run_probe":
                    if "Pegasus probe complete" in text:
                        return result(ok=True, provider=command.provider, status="captured", text=text, capture_method=capture_method)
                    else:
                        return result(ok=False, provider=command.provider, status="manual_fallback_required", reason=f"probe_result_mismatch:{text[:30]}")

                return result(ok=True, provider=command.provider, status="captured", text=text, capture_method=capture_method)

    except asyncio.TimeoutError:
        return result(
            ok=False,
            provider=command.provider,
            status="manual_fallback_required",
            reason=f"provider_timeout_{provider_timeout}s",
            error=f"Hard timeout of {provider_timeout}s exceeded for {command.provider}",
        )
    except Exception as exc:
        import traceback
        traceback.print_exc()
        return result(
            ok=False,
            provider=command.provider,
            status="manual_fallback_required",
            reason=str(exc),
            error=str(exc),
        )

    return result(
        ok=False,
        provider=command.provider,
        status="manual_fallback_required",
        reason=f"unhandled_command:{command.command}",
    )


def run_health_sync() -> dict[str, Any]:
    chrome_path = "/Applications/Google Chrome.app"
    chrome_exists = Path(chrome_path).exists()
    available_rules = sorted(path.name.split(".")[0] for path in PROVIDER_DIR.glob("*.rule.json"))

    ok = chrome_exists
    reason = None
    if not chrome_exists:
        reason = "Chrome not found at /Applications/Google Chrome.app"

    try:
        nodriver_version = importlib.metadata.version("nodriver")
    except importlib.metadata.PackageNotFoundError:
        nodriver_version = "unknown"
    manifest_path = PROVIDER_DIR / "build-manifest.json"
    try:
        build_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        build_manifest = None
    if build_manifest and build_manifest.get("nodriver_version"):
        nodriver_version = build_manifest["nodriver_version"]

    return {
        "ok": ok,
        "worker": "council-automation-worker",
        "python": sys.version.split()[0],
        "nodriver": nodriver_version,
        "chrome": chrome_path if chrome_exists else "missing",
        "rules": available_rules,
        "build_manifest": build_manifest,
        "reason": reason,
    }


async def dispatch_ipc_payload(payload: dict[str, Any]) -> dict[str, Any]:
    cmd = AutomationCommand.from_json(payload)
    if cmd.command == "health_check":
        health_info = run_health_sync()
        return result(
            ok=health_info["ok"],
            provider="system",
            status="worker_ready" if health_info["ok"] else "worker_error",
            reason=health_info["reason"],
        )
    if cmd.command == "set_browser_mode":
        try:
            browser_mode = normalize_browser_mode(cmd.browserMode)
            await get_browser(browser_mode=browser_mode)
            return result(
                ok=True,
                provider="system",
                status="browser_mode_applied",
                reason=browser_mode,
            )
        except Exception as exc:
            return result(
                ok=False,
                provider="system",
                status="browser_mode_failed",
                reason=str(exc),
                error=str(exc),
            )
    if NODRIVER_IMPORT_ERROR:
        return result(
            ok=False,
            provider=cmd.provider or "unknown",
            status="manual_fallback_required",
            reason=f"nodriver_import_missing: {NODRIVER_IMPORT_ERROR}",
        )
    return await run_automation_flow(cmd)


def serve_ndjson(
    input_stream: TextIO,
    output_stream: TextIO,
    dispatcher: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]] = dispatch_ipc_payload,
) -> int:
    """Serve newline-delimited JSON commands for the lifetime of the process."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        for line in input_stream:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
                response = loop.run_until_complete(dispatcher(payload))
            except Exception as exc:
                response = result(
                    ok=False,
                    provider="unknown",
                    status="manual_fallback_required",
                    reason=str(exc),
                )
            output_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            output_stream.flush()
    finally:
        loop.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Pegasus Automation Worker")
    parser.add_argument("--health", action="store_true", help="Run health check")
    parser.add_argument("--probe", type=str, help="Run probe for provider")
    parser.add_argument("--send", type=str, help="Send prompt to provider")
    parser.add_argument("--json", action="store_true", help="Use JSON output / expect JSON input")

    # Check if arguments were passed
    if len(sys.argv) > 1:
        args = parser.parse_args()
        if args.health:
            res = run_health_sync()
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return 0 if res["ok"] else 1

        if args.probe:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            cmd = AutomationCommand(command="run_probe", provider=args.probe, prompt="Reply with exactly this sentence: Pegasus probe complete.", requiresApproval=False)
            res = loop.run_until_complete(run_automation_flow(cmd))
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return 0 if res["ok"] else 1

        if args.send:
            # Stdin prompt
            prompt = sys.stdin.read().strip()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            cmd = AutomationCommand(command="paste_prompt", provider=args.send, prompt=prompt, requiresApproval=True)
            res = loop.run_until_complete(run_automation_flow(cmd))
            sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            return 0 if res["ok"] else 1
    else:
        try:
            lifetime_lock_fd = acquire_worker_lifetime_lock()
        except RuntimeError as exc:
            log(str(exc))
            return 73
        try:
            return serve_ndjson(sys.stdin, sys.stdout)
        finally:
            fcntl.flock(lifetime_lock_fd, fcntl.LOCK_UN)
            os.close(lifetime_lock_fd)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
