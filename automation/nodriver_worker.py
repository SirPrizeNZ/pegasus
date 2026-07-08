from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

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

def log(msg: str):
    pass

class FileLock:
    def __init__(self, name: str = "nodriver_tab_lock", timeout: float = 60.0):
        self.lock_file = Path(tempfile.gettempdir()) / f"{name}.lock"
        self.timeout = timeout
        self.fd = None

    async def __aenter__(self) -> "FileLock":
        start_time = time.time()
        while time.time() - start_time < self.timeout:
            try:
                # Atomically create the lock file
                self.fd = os.open(self.lock_file, os.O_CREAT | os.O_WRONLY | os.O_EXCL)
                return self
            except FileExistsError:
                try:
                    mtime = os.path.getmtime(self.lock_file)
                    if time.time() - mtime > 120.0:
                        # Lock file is older than 120 seconds, assume it's stale and delete it
                        os.unlink(self.lock_file)
                except Exception:
                    pass
                await asyncio.sleep(0.1)
        raise TimeoutError(f"Failed to acquire cross-process lock {self.lock_file} within {self.timeout}s")

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.fd is not None:
            os.close(self.fd)
        try:
            os.unlink(self.lock_file)
        except Exception:
            pass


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
    "kimi": "https://www.kimi.com/",
    "deepseek": "https://chat.deepseek.com/",
}

# Hard timeout per provider (seconds) to prevent hangs
PROVIDER_TIMEOUTS = {
    "chatgpt": 120.0,
    "grok": 90.0,
    "gemini": 120.0,
    "claude": 120.0,
    "zai": 90.0,
    "kimi": 90.0,
    "deepseek": 90.0,
}

POST_INJECTION_DELAY_OVERRIDES = {
    "claude": (4.0, 5.5),
    "kimi": (4.0, 5.5),
    "deepseek": (4.0, 5.5),
}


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


_browser_clean_start_done = False


def close_browser_windows() -> None:
    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to quit'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass

    # Give the browser a moment to exit cleanly before falling back to SIGKILL.
    for _ in range(10):
        if not is_port_open("127.0.0.1", 9222):
            return
        time.sleep(0.2)

    kill_browser_on_port(9222)


def launch_chrome_if_needed(port: int = 9222) -> bool:
    host = "127.0.0.1"
    global _browser_clean_start_done
    if not _browser_clean_start_done:
        log("Closing any existing Chrome windows before launch...")
        close_browser_windows()
        _browser_clean_start_done = True

    if is_port_open(host, port):
        return True

    user_data_dir = Path(tempfile.gettempdir()) / "Pegasus" / "Browser"
    user_data_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "open", "-g", "-na", "Google Chrome", "--args",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--window-position=-2400,-2400",
        "--window-size=1280,800",
    ]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Wait up to 10 seconds for the port to open
    for _ in range(20):
        if is_port_open(host, port):
            return True
        time.sleep(0.5)
    return False


def kill_browser_on_port(port: int = 9222):
    try:
        my_pid = os.getpid()
        # Get PIDs listening on port
        pid_bytes = subprocess.check_output(["lsof", "-t", "-i", f":{port}"])
        pids = pid_bytes.decode().strip().split()
        for pid in pids:
            if pid:
                try:
                    p_val = int(pid)
                    if p_val == my_pid:
                        continue
                except ValueError:
                    continue
                # Send SIGTERM first so the browser shuts down cleanly and saves session cookies
                subprocess.run(["kill", "-15", pid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Wait up to 2 seconds for clean shutdown
        for _ in range(10):
            if not is_port_open("127.0.0.1", port):
                return
            time.sleep(0.2)

        # Fallback to force SIGKILL if still open
        for pid in pids:
            if pid:
                try:
                    p_val = int(pid)
                    if p_val == my_pid:
                        continue
                except ValueError:
                    continue
                subprocess.run(["kill", "-9", pid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
    except Exception:
        pass


async def get_browser(port: int = 9222) -> "uc.Browser":
    """Connect to (or launch) the shared Chrome instance.

    FIX: the launch/zombie-check phase is now wrapped in its own short-lived
    cross-process lock ("nodriver_chrome_launch"). Previously this whole
    block ran unlocked, so when multiple providers were processed close
    together, each one independently saw port 9222 as closed and fired off
    its own `open -na "Google Chrome" --args --remote-debugging-port=9222
    --user-data-dir=...` call against the SAME profile directory. Chrome's
    per-profile SingletonLock means a second concurrent launch against a
    profile that's already mid-startup silently no-ops instead of opening a
    window -- which is why Chrome would "not come up by itself" for
    whichever providers lost that race, and why it consistently affected
    providers later in PROVIDER_URLS order (chatgpt/grok/gemini usually won
    the race, claude/zai/kimi/deepseek usually lost it).

    Now only one process at a time is allowed to decide whether Chrome
    needs to be (re)launched or killed; everyone else just waits for that
    decision to finish and then connects to whatever is already there.
    """
    async with FileLock("nodriver_chrome_launch", timeout=30.0):
        # Check if the port is open but the browser is in a windowless zombie state (0 page tabs)
        if is_port_open("127.0.0.1", port):
            log(f"Port {port} is open. Checking if browser is in a zombie state...")
            try:
                # Connect briefly to check if any tabs exist
                test_browser = await uc.start(host="127.0.0.1", port=port)
                tab_count = len(test_browser.tabs)
                log(f"Current open tab count on port {port}: {tab_count}")
                test_browser.stop()
                if tab_count == 0:
                    log(f"Zombie state detected (0 tabs open). Terminating stale browser on port {port}.")
                    kill_browser_on_port(port)
            except Exception as e:
                log(f"Failed to check browser state: {str(e)}. Terminating stale browser to be safe.")
                kill_browser_on_port(port)

        log(f"Ensuring Chrome/Brave is running on port {port}...")
        if not launch_chrome_if_needed(port):
            log("Error: launch_chrome_if_needed returned False")
            raise RuntimeError("Failed to launch Chrome with remote debugging port 9222")

    # Stagger connection starts to prevent remote-debugging handshake collisions.
    # This can stay outside the lock -- by this point Chrome is confirmed up,
    # so concurrent processes are just racing to open a CDP connection, not
    # racing to launch/kill the browser.
    delay = random.uniform(0.1, 1.2)
    log(f"Staggering nodriver handshake by {delay:.2f}s...")
    await asyncio.sleep(delay)

    for attempt in range(5):
        log(f"Connecting nodriver to port {port} (Attempt {attempt+1}/5)...")
        try:
            browser = await uc.start(host="127.0.0.1", port=port)
            log(f"Successfully connected to browser on port {port}.")
            return browser
        except Exception as e:
            log(f"Connection attempt {attempt+1} failed: {str(e)}")
            if attempt == 4:
                raise e
            await asyncio.sleep(1.0 + random.uniform(0.5, 1.5))


def load_rule(provider: str) -> dict[str, Any] | None:
    path = PROVIDER_DIR / f"{provider}.rule.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


async def find_or_open_tab(
    browser: "uc.Browser",
    url: str,
    clean_stale_thread: bool = True,
    preferred_url: str | None = None,
) -> "uc.Tab":
    log(f"Finding or opening tab for URL: {url}")
    # Try finding an existing tab matching the URL domain
    domain = url.split("//")[-1].split("/")[0]
    if preferred_url:
        for tab in browser.tabs:
            if tab.url == preferred_url:
                log(f"Found exact tab match for '{preferred_url}'. Activating tab...")
                await tab.activate()
                return tab

    for tab in browser.tabs:
        if domain in tab.url:
            log(f"Found existing tab matching domain '{domain}': {tab.url}. Activating tab...")
            await tab.activate()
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
                elif "kimi.com" in domain and "/chat/" in tab.url:
                    clean_url = "https://www.kimi.com/"

                # Navigate to the clean new-chat URL if we are on an old thread
                if clean_url != tab.url:
                    try:
                        log(f"Stale conversation thread detected ({tab.url}). Force navigating to clean landing URL: {clean_url}")
                        await tab.get(clean_url)
                        await asyncio.sleep(2.0)
                    except Exception as e:
                        log(f"Failed to navigate tab to clean URL: {str(e)}")
            return tab

    # Otherwise open new tab (always pass new_tab=True to avoid StopIteration)
    if "claude.ai" in url:
        url = "https://claude.ai/new"
    log(f"No existing tab matching domain '{domain}' found. Opening new tab: {url}")
    return await browser.get(url, new_tab=True)


async def wait_for_element(tab: "uc.Tab", selectors: list[str], timeout: float = 10.0) -> "uc.Element | None":
    start_time = time.time()
    while time.time() - start_time < timeout:
        for selector in selectors:
            try:
                el = await tab.select(selector)
                if el:
                    return el
            except Exception:
                continue
        await asyncio.sleep(0.5)
    return None


async def wait_for_last_element(tab: "uc.Tab", selectors: list[str], timeout: float = 10.0) -> "uc.Element | None":
    start_time = time.time()
    while time.time() - start_time < timeout:
        for selector in selectors:
            try:
                els = await tab.select_all(selector)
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
            els = await tab.select_all(selector)
            if els:
                count = max(count, len(els))
        except Exception:
            pass
    return count


async def sleep_jitter(min_seconds: float, max_seconds: float) -> None:
    await asyncio.sleep(random.uniform(min_seconds, max_seconds))


async def wait_for_page_ready(tab: "uc.Tab", timeout: float = 20.0) -> bool:
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            ready_state = await tab.evaluate("document.readyState")
            if ready_state == "complete":
                return True
        except Exception:
            pass
        await asyncio.sleep(0.25)
    return False


async def scroll_to_bottom(tab: "uc.Tab") -> None:
    try:
        await tab.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    except Exception:
        pass


async def maybe_click_new_chat(tab: "uc.Tab", rule: dict[str, Any], provider: str) -> bool:
    new_chat_rule = rule.get("new_chat") or {}
    selectors = get_selectors(new_chat_rule)
    if not selectors:
        return False

    log(f"Looking for new chat control for {provider} using selectors: {selectors}")
    new_chat_el = await wait_for_element(tab, selectors, timeout=8.0)
    if not new_chat_el:
        log(f"New chat control not found for {provider}. Continuing on the current page.")
        return False

    try:
        await new_chat_el.click()
        await wait_for_page_ready(tab, timeout=15.0)
        await sleep_jitter(0.8, 1.8)
        log(f"Clicked new chat control for {provider}.")
        return True
    except Exception as e:
        log(f"Failed to click new chat control for {provider}: {str(e)}")
        return False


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

    if len(prompt) < 900:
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
        await asyncio.sleep(0.8)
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


async def send_prompt_on_loaded_tab(
    tab: "uc.Tab",
    provider: str,
    prompt: str,
    rule: dict[str, Any],
    provider_states: dict[str, dict[str, Any]],
    session_id: str,
) -> bool:
    input_selectors = get_selectors(rule.get("input"))
    log(f"Locating input textbox using selectors: {input_selectors}")
    input_el = await wait_for_element(tab, input_selectors, timeout=8)
    if not input_el:
        log(f"Error: Input textbox not found for {provider}")
        provider_states[provider]["status"] = "error"
        provider_states[provider]["reason"] = "input_textbox_not_found"
        return False

    await maybe_click_new_chat(tab, rule, provider)

    # Re-check after any new-chat navigation.
    input_el = await wait_for_element(tab, input_selectors, timeout=8)
    if not input_el:
        log(f"Error: Input textbox not found for {provider} after new-chat navigation")
        provider_states[provider]["status"] = "error"
        provider_states[provider]["reason"] = "input_textbox_not_found"
        return False

    emit_session_event(session_id, {
        "kind": "tab_opened",
        "provider": provider,
        "promptNodeId": session_id,
    })

    before_sig = await get_conversation_signature(tab, provider)
    log(f"Captured beforeSig for {provider}: {before_sig}")
    provider_states[provider]["before_sig"] = before_sig

    log(f"Focusing and inserting prompt into {provider}...")
    provider_states[provider]["prompt_insert_method"] = await insert_prompt_text(tab, input_el, prompt, provider)

    emit_session_event(session_id, {
        "kind": "prompt_injected",
        "provider": provider,
        "promptNodeId": session_id,
    })

    await sleep_jitter(1.0, 3.0)

    send_selectors = get_selectors(rule.get("send"))
    prompt_submitted = False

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
                for _ in range(4):
                    if await wait_until_user_prompt_appears(tab, provider, prompt, before_sig, timeout=0.5):
                        log("Prompt echo detected after click.")
                        prompt_submitted = True
                        break
        except Exception as e:
            log(f"Click attempt failed: {str(e)}")

    if not prompt_submitted:
        log("Try 2: Attempting JS click on send buttons...")
        for sel in send_selectors:
            try:
                sel_query = sel.replace("'", "\\'")
                await tab.evaluate(f"document.querySelector('{sel_query}')?.click()")
                log(f"JS clicked selector: {sel}. Verifying echo...")
                for _ in range(4):
                    if await wait_until_user_prompt_appears(tab, provider, prompt, before_sig, timeout=0.5):
                        log("Prompt echo detected after JS click.")
                        prompt_submitted = True
                        break
                if prompt_submitted:
                    break
            except Exception as e:
                log(f"JS click on {sel} failed: {str(e)}")

    if not prompt_submitted:
        log("Try 3: Pressing Enter key on input field...")
        try:
            await input_el.focus()
            await input_el.send_keys("\n")
            log("Sent Enter key. Verifying echo...")
            for _ in range(4):
                if await wait_until_user_prompt_appears(tab, provider, prompt, before_sig, timeout=0.5):
                    log("Prompt echo detected after Enter key.")
                    prompt_submitted = True
                    break
        except Exception as e:
            log(f"Enter keypress failed: {str(e)}")

    if not prompt_submitted:
        log("Try 4: Dispatching Keydown Enter Event...")
        try:
            await input_el.focus()
            await tab.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', code: 'Enter', keyCode: 13, bubbles: true}))")
            log("Dispatched Keydown Enter Event. Verifying echo...")
            for _ in range(4):
                if await wait_until_user_prompt_appears(tab, provider, prompt, before_sig, timeout=0.5):
                    log("Prompt echo detected after Keydown Enter event.")
                    prompt_submitted = True
                    break
        except Exception as e:
            log(f"Keydown Enter dispatch failed: {str(e)}")

    log("Running final 12s prompt echo verification...")
    prompt_echo_verified = await wait_until_user_prompt_appears(tab, provider, prompt, before_sig, timeout=12.0)
    log(f"Prompt echo verified: {prompt_echo_verified}")

    after_send_sig = await get_conversation_signature(tab, provider)
    log(f"Captured after_send_sig for {provider}: {after_send_sig}")
    provider_states[provider]["after_send_sig"] = after_send_sig

    if prompt_submitted or prompt_echo_verified:
        emit_session_event(session_id, {
            "kind": "prompt_sent",
            "provider": provider,
            "promptNodeId": session_id,
        })
        log(f"Successfully submitted prompt to {provider}.")
        provider_states[provider]["status"] = "submitted"
        provider_states[provider]["ok"] = True
        provider_states[provider]["active_tab_url"] = tab.url
        return True

    log(f"Failed to verify prompt submission for {provider}.")
    provider_states[provider]["status"] = "error"
    provider_states[provider]["reason"] = "send_verification_failed"
    provider_states[provider]["error"] = "Failed to submit prompt (prompt echo not verified)."
    return False


# ---------------------------------------------------------------------------
# CONVERSATION SIGNATURE: before/after state verification
# ---------------------------------------------------------------------------

def _hash_text(text: str) -> str:
    """Return a short hash of text for comparison."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


async def get_conversation_signature(tab: "uc.Tab", provider: str) -> dict[str, Any]:
    """Capture the current conversation state BEFORE sending a prompt.

    Returns a signature dict with:
      - assistant_count: number of assistant messages
      - last_assistant_text_hash: hash of the last assistant message text
      - last_user_text_hash: hash of the last user message text
    """
    sig = {
        "assistant_count": 0,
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

        elif provider == "zai":
            js = """
            (() => {
                const assistants = Array.from(document.querySelectorAll('div.chat-assistant'));
                const users = Array.from(document.querySelectorAll('div.chat-user, div.chat-human'));
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                const lastU = users.length ? users[users.length - 1] : null;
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

        elif provider == "chatgpt":
            js = """
            (() => {
                const turns = Array.from(document.querySelectorAll('section[data-testid^="conversation-turn-"]'));
                const assistants = turns.filter(t => t.querySelector('[data-message-author-role="assistant"]'));
                const users = turns.filter(t => t.querySelector('[data-message-author-role="user"]'));
                const lastA = assistants.length ? assistants[assistants.length - 1] : null;
                const lastU = users.length ? users[users.length - 1] : null;
                const aEl = lastA ? lastA.querySelector('[data-message-author-role="assistant"]') : null;
                const uEl = lastU ? lastU.querySelector('[data-message-author-role="user"]') : null;
                return JSON.stringify({
                    assistant_count: assistants.length,
                    last_assistant_text: aEl ? aEl.innerText.trim() : '',
                    last_user_text: uEl ? uEl.innerText.trim() : ''
                });
            })()
            """
            raw = await tab.evaluate(js)
            if raw:
                data = json.loads(raw)
                sig["assistant_count"] = data.get("assistant_count", 0)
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
    start_time = time.time()

    while time.time() - start_time < timeout:
        try:
            new_sig = await get_conversation_signature(tab, provider)
            # The user text hash should have changed
            if new_sig["last_user_text_hash"] != before_sig["last_user_text_hash"]:
                # Verify the new user message contains our prompt prefix
                js = _get_last_user_text_js(provider)
                if js:
                    last_user_text = await tab.evaluate(js)
                    if last_user_text and prompt_prefix in last_user_text.strip().lower():
                        return True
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
            const turns = Array.from(document.querySelectorAll('section[data-testid^="conversation-turn-"]'));
            const users = turns.filter(t => t.querySelector('[data-message-author-role="user"]'));
            const last = users.length ? users[users.length - 1] : null;
            const el = last ? last.querySelector('[data-message-author-role="user"]') : null;
            return el ? el.innerText.trim() : '';
        })()
        """,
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
) -> bool:
    """Wait until a NEW assistant response appears (different from before-state).

    A response is "new" when:
      - assistant_count increased, OR
      - last_assistant_text_hash changed
    """
    start_time = time.time()

    while time.time() - start_time < timeout:
        try:
            new_sig = await get_conversation_signature(tab, provider)
            if (new_sig["assistant_count"] > before_sig["assistant_count"] or
                    (new_sig["last_assistant_text_hash"] != before_sig["last_assistant_text_hash"] and
                     new_sig["last_assistant_text_hash"] != "")):
                return True
        except Exception:
            pass
        await asyncio.sleep(0.8)

    return False


async def wait_until_response_finished(
    tab: "uc.Tab",
    provider: str,
    timeout: float = 120.0,
) -> bool:
    """Wait until the assistant response has finished streaming.

    Detects completion by checking that the last assistant message text
    is stable for several seconds and that provider-specific stop/streaming
    indicators are gone. This prevents copying partial answers while the model
    is still writing.
    """
    start_time = time.time()
    last_text = ""
    stable_since = 0.0
    last_focus_time = 0.0
    stable_seconds = 6.0

    while time.time() - start_time < timeout:
        try:
            # Stagger tab focus checks to avoid focus-stealing collisions (4-second intervals)
            now = time.time()
            if now - last_focus_time > 4.0:
                try:
                    await tab.activate()
                    last_focus_time = now
                except Exception:
                    pass

            current_text = await extract_response_text(tab, provider)

            # Determine status indicators
            busy = False
            stop_or_cancel = False
            thinking = False

            if provider == "chatgpt":
                status_str = await tab.evaluate("""
                JSON.stringify((() => {
                    const stopSelectors = [
                        'button[aria-label="Stop generating"]',
                        'button[aria-label="Stop streaming"]',
                        'button[data-testid="stop-button"]'
                    ];
                    const hasStopSelector = stopSelectors.some(sel => !!document.querySelector(sel));
                    const buttons = Array.from(document.querySelectorAll('button'));
                    const hasStopLabel = buttons.some(button => {
                        const label = `${button.getAttribute('aria-label') || ''} ${button.innerText || ''}`.toLowerCase();
                        return label.includes('stop generating') || label.includes('stop streaming') || label.trim() === 'stop';
                    });
                    return {
                        stopOrCancel: hasStopSelector || hasStopLabel
                    };
                })())
                """)
                if status_str:
                    status = json.loads(status_str)
                    stop_or_cancel = status.get("stopOrCancel", False)

            elif provider == "claude":
                is_streaming = await tab.evaluate(
                    "!!document.querySelector('[data-is-streaming=\\\"true\\\"]')"
                )
                stop_or_cancel = bool(is_streaming)

            elif provider == "deepseek":
                is_streaming = await tab.evaluate(
                    "!!document.querySelector('.ds-message-stop, .ds-stop-button, button.ds-button--primary')"
                )
                stop_or_cancel = bool(is_streaming)

            elif provider == "gemini":
                status_str = await tab.evaluate("""
                JSON.stringify((() => {
                    const busyEl = document.querySelector('[aria-busy="true"], .generating, .loading');
                    const busy = !!busyEl;
                    const buttons = Array.from(document.querySelectorAll('button'));
                    const hasStopOrCancel = buttons.some(button => {
                        const label = `${button.getAttribute('aria-label') || ''} ${button.innerText || ''}`.toLowerCase();
                        return label.includes('stop') || label.includes('cancel');
                    });
                    const overlay = document.querySelector('thinking-overlay');
                    const hasThinkingOverlay = !!(overlay && (overlay.children.length > 0 || (overlay.innerText && overlay.innerText.trim())));
                    return {
                        busy: busy,
                        stopOrCancel: hasStopOrCancel,
                        thinking: hasThinkingOverlay
                    };
                })())
                """)
                if status_str:
                    status = json.loads(status_str)
                    busy = status.get("busy", False)
                    stop_or_cancel = status.get("stopOrCancel", False)
                    thinking = status.get("thinking", False)

            elif provider in ("grok", "kimi", "zai"):
                status_str = await tab.evaluate("""
                JSON.stringify((() => {
                    const busy = document.querySelector('[aria-busy="true"], [data-is-streaming="true"], .streaming, .generating, .loading');
                    const buttons = Array.from(document.querySelectorAll('button'));
                    const hasStopOrCancel = buttons.some(button => {
                        const label = `${button.getAttribute('aria-label') || ''} ${button.innerText || ''}`.toLowerCase();
                        return label.includes('stop generating') || label.includes('stop streaming') || label.trim() === 'stop';
                    });
                    return {
                        busy: !!busy,
                        stopOrCancel: hasStopOrCancel
                    };
                })())
                """)
                if status_str:
                    status = json.loads(status_str)
                    busy = status.get("busy", False)
                    stop_or_cancel = status.get("stopOrCancel", False)

            # Determine reset reason
            reset_reason = None
            if not current_text:
                reset_reason = "empty response text"
            elif current_text != last_text:
                reset_reason = f"text changed (len: {len(last_text)} -> {len(current_text)})"
            elif busy:
                reset_reason = "busy/loading indicator active"
            elif stop_or_cancel:
                reset_reason = "stop/cancel button visible"
            elif thinking:
                reset_reason = "thinking overlay active"

            if reset_reason:
                if stable_since != 0.0:
                    log(f"[{provider}] Stability timer reset: {reset_reason}")
                stable_since = 0.0
                last_text = current_text
            else:
                if stable_since == 0.0:
                    stable_since = time.time()
                    log(f"[{provider}] Stability timer started (waiting for {stable_seconds}s stability)")

            if stable_since > 0.0:
                elapsed = time.time() - stable_since
                if elapsed >= stable_seconds:
                    log(f"[{provider}] Response finished successfully (stable for {elapsed:.1f}s, no active indicators)")
                    return True

        except Exception as e:
            log(f"[{provider}] Error in wait_until_response_finished tick: {str(e)}")

        await asyncio.sleep(0.8)

    # Timeout: accept whatever we have if there's any text
    log(f"[{provider}] Wait timed out after {timeout}s. Accept final text state.")
    return bool(last_text)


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
                return last ? last.innerText.trim() : '';
            })()
            """)
            return text or ""

        elif provider == "chatgpt":
            text = await tab.evaluate("""
            (() => {
                const turns = Array.from(document.querySelectorAll('section[data-testid^="conversation-turn-"]'));
                const assistantTurns = turns.filter(t =>
                    t.querySelector('[data-message-author-role="assistant"]') || t.querySelector('.markdown')
                );
                const last = assistantTurns.length ? assistantTurns[assistantTurns.length - 1] : null;
                if (!last) {
                    const markdowns = Array.from(document.querySelectorAll('.markdown'));
                    return markdowns.length ? markdowns[markdowns.length - 1].innerText.trim() : '';
                }
                const el = last.querySelector('[data-message-author-role="assistant"]') || last.querySelector('.markdown');
                return el ? el.innerText.trim() : '';
            })()
            """)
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
                return last.innerText.trim();
            })()
            """)
            return text or ""

        elif provider == "gemini":
            text = await tab.evaluate("""
            (() => {
                const responses = Array.from(document.querySelectorAll('model-response'));
                const last = responses.length ? responses[responses.length - 1] : null;
                if (last) return last.innerText.trim();
                // Fallback to general container only if tag is missing
                const fallbacks = Array.from(document.querySelectorAll('.response-container'));
                const lastFallback = fallbacks.length ? fallbacks[fallbacks.length - 1] : null;
                return lastFallback ? lastFallback.innerText.trim() : '';
            })()
            """)
            return text or ""

        elif provider == "kimi":
            text = await tab.evaluate("""
            (() => {
                const assistants = Array.from(document.querySelectorAll('.segment.segment-assistant, .segment-assistant'));
                const last = assistants.length ? assistants[assistants.length - 1] : null;
                if (!last) return '';
                const content = last.querySelector('.segment-content, .segment-error, .markdown-container');
                return content ? content.innerText.trim() : last.innerText.trim();
            })()
            """)
            return text or ""

    except Exception:
        pass

    return ""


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
    if direct_text:
        # Sync clipboard so manual paste still works
        _set_clipboard(direct_text)
        if provider == "chatgpt":
            log(f"[ChatGPT] Extracted via DOM (primary). Hash: {hashlib.sha256(direct_text.encode('utf-8', errors='replace')).hexdigest()[:16]}")
        return direct_text, "direct_dom"

    # FALLBACK: Legacy click-based copy for providers where DOM extraction failed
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
    start_time = time.time()
    pre_hash = hashlib.sha256(pre_clipboard.encode("utf-8", errors="replace")).hexdigest()[:16] if pre_clipboard else "empty"
    prompt_hash = hashlib.sha256(prompt.encode("utf-8", errors="replace")).hexdigest()[:16] if prompt else "empty"
    
    while time.time() - start_time < timeout:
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
        await wait_for_text_stable(tab)
        return True

    start_time = time.time()
    capture_rule = rule.get("capture") or rule.get("copy") or {}
    copy_selectors = get_selectors(capture_rule)
    container_selector = capture_rule.get("container")
    copy_js = capture_rule.get("copy_js")

    # Wait until count increases
    while time.time() - start_time < timeout:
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

def session_error_result(command: AutomationCommand, reason: str, error: str | None = None) -> dict[str, Any]:
    session_id = command.sessionId or "default_session"
    providers = command.providers or ([command.provider] if command.provider else [])
    provider_payload: dict[str, Any] = {}
    for provider in providers:
        provider_payload[provider] = {
            "ok": False,
            "provider": provider,
            "status": "error",
            "reason": reason,
            "error": error or reason,
        }
    return {
        "ok": False,
        "status": "failed",
        "sessionId": session_id,
        "providers": provider_payload,
    }

async def handle_prompt_session(command: AutomationCommand) -> dict[str, Any]:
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
                    tab = await find_or_open_tab(browser, url, clean_stale_thread=True)
                    log(f"Tab acquired for {p}. Activating and waiting 1.0s...")
                    await tab.activate()
                    await wait_for_page_ready(tab, timeout=15.0)
                    await sleep_jitter(0.8, 1.8)
                    
                    # Verify input box exists
                    input_selectors = get_selectors(rule.get("input"))
                    log(f"Checking for input box using selectors: {input_selectors}")
                    input_el = await wait_for_element(tab, input_selectors, timeout=8)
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

    # ---------------- PHASE 2: SEQUENTIAL SENDING ----------------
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
                    tab = await find_or_open_tab(browser, url, clean_stale_thread=True)
                    log(f"Tab acquired for sending to {p}. Activating tab...")
                    await tab.activate()
                    await wait_for_page_ready(tab, timeout=15.0)
                    await sleep_jitter(0.6, 1.4)
                    emit_session_event(session_id, {
                        "kind": "tab_opened",
                        "provider": p,
                        "promptNodeId": session_id,
                    })
                    
                    input_selectors = get_selectors(rule.get("input"))
                    log(f"Locating input textbox using selectors: {input_selectors}")
                    input_el = await wait_for_element(tab, input_selectors, timeout=8)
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
                        
                    delay_min, delay_max = POST_INJECTION_DELAY_OVERRIDES.get(p, (1.0, 3.0))
                    await sleep_jitter(delay_min, delay_max)
                    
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
        
        start_harvest_time = time.time()
        # Run harvest scheduler loop (max timeout 10 minutes total).
        # Long answers can legitimately take several minutes across all providers.
        while pending_harvest and (time.time() - start_harvest_time < 600.0):
            elapsed = time.time() - start_harvest_time
            log(f"Harvest loop tick. Elapsed: {elapsed:.1f}s. Pending: {pending_harvest}")
            for p in list(pending_harvest):
                rule = load_rule(p)
                url = rule.get("open", {}).get("url") or rule.get("url") or PROVIDER_URLS.get(p)
                try:
                    log(f"Polling {p}... Reusing tab in background...")
                    tab = await find_or_open_tab(
                        browser,
                        url,
                        clean_stale_thread=False,
                        preferred_url=provider_states[p].get("active_tab_url"),
                    )
                    await wait_for_page_ready(tab, timeout=10.0)
                    await sleep_jitter(0.4, 1.0)
                    
                    # Check if new response appeared
                    before_sig = provider_states[p].get("before_sig", {})
                    log(f"Checking if assistant response appeared for {p}...")
                    new_response_appeared = await wait_until_new_assistant_response(tab, p, before_sig, timeout=4.0)
                    log(f"New response appeared for {p}: {new_response_appeared}")
                    
                    if new_response_appeared:
                        # Wait for streaming to finish (stable text)
                        log(f"Waiting for response text to stabilize (streaming complete) for {p}...")
                        await wait_until_response_finished(tab, p, timeout=180.0)
                        
                        # Extract response text
                        capture_rule = rule.get("capture") or rule.get("copy") or {}
                        log(f"Extracting text using rule: {capture_rule}")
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

    try:
        browser = await get_browser()
        async with FileLock("nodriver_tab_navigation", timeout=90.0):
            tab = await find_or_open_tab(browser, provider_url, clean_stale_thread=(command.command != "wait_for_response" and command.command != "copy_latest_response"))

            # Resize and move Chrome to rightmost 400px using macOS AppleScript
            try:
                applescript = """
                tell application "Finder"
                    set _bounds to bounds of window of desktop
                    set _width to item 3 of _bounds
                    set _height to item 4 of _bounds
                end tell
                tell application "Google Chrome"
                    if (count of windows) > 0 then
                        set bounds of front window to {(_width - 400), 0, _width, _height}
                    end if
                end tell
                """
                subprocess.Popen(["osascript", "-e", applescript])
            except Exception:
                pass

            # Wait a moment for page load
            await wait_for_page_ready(tab, timeout=15.0)
            await sleep_jitter(0.8, 1.8)

            # Open Provider Command
            if command.command == "open_provider":
                input_selectors = get_selectors(rule.get("input"))
                input_el = await wait_for_element(tab, input_selectors, timeout=15)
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

                # Run dismiss_js to handle any popups (e.g. Z.ai busy hours)
                dismiss_js = rule.get("dismiss_js")
                if dismiss_js:
                    try:
                        await tab.evaluate(dismiss_js)
                        await sleep_jitter(0.8, 1.4)
                    except Exception:
                        pass

                input_selectors = get_selectors(rule.get("input"))
                input_el = await wait_for_element(tab, input_selectors, timeout=15)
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

                # Wait briefly to let UI register text
                await sleep_jitter(1.0, 3.0)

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
                    input_el = await wait_for_element(tab, input_selectors, timeout=2)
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
                    input_el = await wait_for_element(tab, input_selectors, timeout=2)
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

                if prompt_submitted:
                    await sleep_jitter(0.5, 1.5)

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
                    await wait_until_response_finished(
                        tab, command.provider, timeout=60.0
                    )

                # ---- STEP 6: Extract text using direct DOM selectors ----
                capture_rule = rule.get("capture") or rule.get("copy") or {}
                await scroll_to_bottom(tab)
                await sleep_jitter(0.6, 1.4)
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
                await sleep_jitter(0.6, 1.4)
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

    return {
        "ok": ok,
        "worker": "council-automation-worker",
        "python": sys.version.split()[0],
        "nodriver": "installed",
        "chrome": chrome_path if chrome_exists else "missing",
        "rules": available_rules,
        "reason": reason,
    }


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
        # Standard stdin command IPC loop for Swift AutomationBridge
        try:
            if NODRIVER_IMPORT_ERROR:
                response = result(
                    ok=False,
                    provider="unknown",
                    status="manual_fallback_required",
                    reason=f"nodriver_import_missing: {NODRIVER_IMPORT_ERROR}",
                )
                sys.stdout.write(json.dumps(response, ensure_ascii=False))
                sys.stdout.flush()
                return 1

            stdin_data = sys.stdin.read().strip()
            if not stdin_data:
                payload = {}
            else:
                payload = json.loads(stdin_data)

            cmd = AutomationCommand.from_json(payload)
            if cmd.command == "health_check":
                health_info = run_health_sync()
                # Return compatible result format
                response = result(
                    ok=health_info["ok"],
                    provider="system",
                    status="worker_ready" if health_info["ok"] else "worker_error",
                    reason=health_info["reason"],
                )
            else:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                response = loop.run_until_complete(run_automation_flow(cmd))
        except Exception as exc:
            response = result(
                ok=False,
                provider="unknown",
                status="manual_fallback_required",
                reason=str(exc),
            )
        sys.stdout.write(json.dumps(response, ensure_ascii=False))
        sys.stdout.flush()
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
