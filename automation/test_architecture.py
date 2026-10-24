import asyncio
import inspect
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from automation import nodriver_worker
from automation.commands import AutomationCommand


class PersistentIPCFormattingTests(unittest.TestCase):
    def test_ndjson_server_handles_multiple_commands_in_one_process(self):
        input_stream = io.StringIO('{"sequence": 1}\n{"sequence": 2}\n')
        output_stream = io.StringIO()
        seen = []

        async def dispatch(payload):
            seen.append(payload["sequence"])
            return {"ok": True, "sequence": payload["sequence"]}

        nodriver_worker.serve_ndjson(input_stream, output_stream, dispatch)

        responses = [
            json.loads(line)
            for line in output_stream.getvalue().splitlines()
        ]
        self.assertEqual(seen, [1, 2])
        self.assertEqual([response["sequence"] for response in responses], [1, 2])

    def test_chrome_launcher_never_quits_global_chrome(self):
        source = inspect.getsource(nodriver_worker.launch_chrome_if_needed)
        self.assertNotIn("osascript", source)
        self.assertNotIn("quit", source.lower())

    def test_browser_mode_defaults_to_visible_diagnostic(self):
        self.assertEqual(
            nodriver_worker.normalize_browser_mode(None),
            nodriver_worker.VISIBLE_DIAGNOSTIC,
        )

    def test_headless_launch_uses_current_chrome_and_same_profile(self):
        command = nodriver_worker.chrome_launch_command(
            9222,
            nodriver_worker.HEADLESS_EXPERIMENTAL,
        )
        self.assertEqual(command[0], str(nodriver_worker.CHROME_EXECUTABLE))
        self.assertIn("--headless=new", command)
        self.assertIn(
            f"--user-data-dir={nodriver_worker.PEGASUS_PROFILE}",
            command,
        )
        self.assertNotIn("--window-position=80,80", command)

    def test_visible_launch_does_not_enable_headless(self):
        command = nodriver_worker.chrome_launch_command(
            9222,
            nodriver_worker.VISIBLE_DIAGNOSTIC,
        )
        self.assertNotIn("--headless=new", command)
        self.assertIn("--window-position=80,80", command)

    def test_visible_browser_reveal_survives_optional_positioning_timeout(self):
        timeout = subprocess.TimeoutExpired(["osascript", "-e", "script"], 5.0)
        with patch.object(nodriver_worker.subprocess, "run", side_effect=timeout):
            nodriver_worker.reveal_dedicated_chrome_windows(1234, activate=True)

    def test_visible_browser_reveal_survives_optional_positioning_failure(self):
        completed = subprocess.CompletedProcess(
            ["osascript", "-e", "script"],
            returncode=1,
            stdout="",
            stderr="System Events unavailable",
        )
        with patch.object(nodriver_worker.subprocess, "run", return_value=completed):
            nodriver_worker.reveal_dedicated_chrome_windows(1234, activate=True)

    def test_hidden_headed_launch_is_normal_chrome_offscreen(self):
        command = nodriver_worker.chrome_launch_command(
            9222,
            nodriver_worker.HIDDEN_HEADED,
        )
        self.assertNotIn("--headless=new", command)
        self.assertIn("--no-startup-window", command)
        self.assertNotIn("about:blank", command)

    def test_hidden_headed_process_launch_requests_no_activation(self):
        command = nodriver_worker.chrome_process_launch_command(
            9222,
            nodriver_worker.HIDDEN_HEADED,
        )
        self.assertEqual(command[:6], [
            "open",
            "-g",
            "-n",
            "-b",
            "com.google.Chrome",
            "--args",
        ])
        self.assertNotIn("-a", command)

    def test_cdp_hidden_launch_has_no_headless_flag_or_startup_window(self):
        command = nodriver_worker.chrome_launch_command(
            9222,
            nodriver_worker.CDP_HIDDEN_EXPERIMENTAL,
        )
        self.assertNotIn("--headless=new", command)
        self.assertIn("--no-startup-window", command)

    def test_cdp_hidden_target_is_protocol_hidden_and_unfocused(self):
        source = inspect.getsource(nodriver_worker.open_cdp_hidden_target)
        self.assertIn("hidden=True", source)
        self.assertIn("background=True", source)
        self.assertIn("focus=False", source)

    def test_cdp_hidden_prompt_session_replaces_stale_provider_target(self):
        source = inspect.getsource(nodriver_worker.find_or_open_tab)
        self.assertIn("replace_cdp_hidden_target", source)
        self.assertIn("clean_stale_thread", source)

    def test_cdp_hidden_mode_does_not_share_visible_chrome_process(self):
        self.assertFalse(
            nodriver_worker.browser_modes_can_share_process(
                nodriver_worker.VISIBLE_DIAGNOSTIC,
                nodriver_worker.CDP_HIDDEN_EXPERIMENTAL,
            )
        )

    def test_hidden_mode_targets_profile_scoped_chrome_pid(self):
        visibility_source = inspect.getsource(
            nodriver_worker.set_dedicated_chrome_hidden
        )
        application_source = inspect.getsource(
            nodriver_worker.running_application_for_pid
        )
        process_source = inspect.getsource(
            nodriver_worker.dedicated_chrome_processes
        )
        self.assertIn("running_application_for_pid", visibility_source)
        self.assertIn("NSRunningApplication", application_source)
        self.assertIn("runningApplicationWithProcessIdentifier", application_source)
        self.assertIn("--user-data-dir=", process_source)

    def test_offscreen_windows_remain_normal_headed_targets(self):
        source = inspect.getsource(nodriver_worker.open_offscreen_window)
        self.assertIn("new_window=True", source)
        self.assertIn("focus=False", source)
        self.assertIn("left=-10000", source)
        self.assertNotIn("restore_application_focus", source)

    def test_hidden_headed_reuses_provider_window_across_commands(self):
        source = inspect.getsource(nodriver_worker.find_or_open_tab)
        existing_match = source.index("Found existing tab matching domain")
        new_window = source.index("Opening one off-screen window")
        self.assertLess(existing_match, new_window)
        self.assertIn(
            "if _browser_mode == HIDDEN_HEADED:\n                return tab",
            source,
        )

    def test_hidden_mode_contains_stale_diagnostic_windows_via_cdp(self):
        source = inspect.getsource(
            nodriver_worker.contain_browser_windows_offscreen
        )
        self.assertIn("get_window_for_target", source)
        self.assertIn("set_window_bounds", source)
        self.assertIn("left=-10000", source)
        get_browser_source = inspect.getsource(nodriver_worker.get_browser)
        self.assertIn("contain_browser_windows_offscreen", get_browser_source)

    def test_hidden_mode_creates_background_unfocused_targets(self):
        source = inspect.getsource(nodriver_worker.open_background_tab)
        self.assertIn("background=True", source)
        self.assertIn("focus=False", source)

    def test_hidden_mode_can_claim_initial_headed_tab(self):
        source = inspect.getsource(nodriver_worker.claim_initial_blank_tab)
        self.assertIn("about:blank", source)
        self.assertIn("blank_tab.get(url)", source)

    def test_hidden_mode_creates_first_window_unfocused_and_offscreen(self):
        source = inspect.getsource(
            nodriver_worker.ensure_hidden_headed_initial_window
        )
        self.assertIn("new_window=True", source)
        self.assertIn("left=-10000", source)
        self.assertIn("focus=False", source)
        self.assertIn("restore_application_focus", source)

    def test_hidden_mode_does_not_restore_focus_to_dedicated_chrome(self):
        source = inspect.getsource(nodriver_worker.remember_external_focus)
        self.assertIn("dedicated_chrome_processes()", source)
        self.assertIn("current_pid not in dedicated_pids", source)

    def test_failure_fixture_capture_does_not_read_browser_secrets(self):
        source = inspect.getsource(nodriver_worker.capture_failure_fixture)
        self.assertNotIn("document.cookie", source)
        self.assertNotIn("localStorage", source)
        self.assertNotIn("sessionStorage", source)

    def test_failure_fixture_sanitises_email_and_bearer_token(self):
        sanitised = nodriver_worker.sanitize_fixture_text(
            "user@example.com Bearer abcdefghijklmnopqrstuvwxyz"
        )
        self.assertNotIn("user@example.com", sanitised)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", sanitised)

    def test_chatgpt_stop_answering_is_an_active_generation_signal(self):
        source = inspect.getsource(nodriver_worker.get_response_activity)
        self.assertIn("stop answering", source)

    def test_capture_rejects_extracted_prompt_echo(self):
        source = inspect.getsource(
            nodriver_worker.capture_submitted_provider
        )
        self.assertIn("extraction_matched_prompt", source)
        self.assertIn('" ".join(text.split())', source)

    def test_zai_final_action_is_scoped_to_latest_message(self):
        source = inspect.getsource(nodriver_worker.get_response_activity)
        self.assertIn("lastMessage.querySelectorAll('button.copy-response-button')", source)

    def test_swift_commands_include_selected_browser_mode(self):
        source = (
            Path(__file__).parents[1]
            / "App/Pegasus/Views/AppShellView.swift"
        ).read_text()
        self.assertEqual(
            source.count("browserMode: AutomationBrowserMode.selected"),
            2,
        )

    def test_retry_contract_targets_only_one_provider(self):
        source = (
            Path(__file__).parents[1]
            / "App/Pegasus/Views/AppShellView.swift"
        ).read_text()
        retry_start = source.index("private func triggerAutomation")
        retry_source = source[retry_start:retry_start + 5000]
        self.assertIn("providers: [targetProvider]", retry_source)
        self.assertIn("sessionId: UUID().uuidString", retry_source)

    def test_swift_bridge_has_watchdog_without_automatic_replay(self):
        source = (
            Path(__file__).parents[1]
            / "App/Pegasus/AutomationBridge/AutomationBridge.swift"
        ).read_text()
        self.assertIn("DispatchSource.makeTimerSource", source)
        catch_block = source[source.index("} catch {"):source.index("private func ensureRunning")]
        self.assertNotIn("return try writeAndRead(commandData)", catch_block)

    def test_swift_watchdog_waits_for_old_worker_before_restart(self):
        source = (
            Path(__file__).parents[1]
            / "App/Pegasus/AutomationBridge/AutomationBridge.swift"
        ).read_text()
        stop_source = source[source.index("private func stop()"):]
        self.assertIn("process.terminate()", stop_source)
        self.assertIn("kill(process.processIdentifier, SIGKILL)", stop_source)
        self.assertIn("while process.isRunning", stop_source)

    def test_swift_session_watchdog_exceeds_longest_provider_deadline(self):
        source = (
            Path(__file__).parents[1]
            / "App/Pegasus/AutomationBridge/AutomationBridge.swift"
        ).read_text()
        send_session = source[source.index("func sendSession"):]
        self.assertIn("timeout: 300", send_session)
        self.assertGreater(
            300,
            nodriver_worker.PREFLIGHT_TIMEOUT
            + max(nodriver_worker.PROVIDER_TIMEOUTS.values()),
        )

    def test_persistent_worker_has_process_lifetime_singleton_lock(self):
        source = inspect.getsource(nodriver_worker.acquire_worker_lifetime_lock)
        self.assertIn("LOCK_EX | fcntl.LOCK_NB", source)
        self.assertIn("time.monotonic()", source)
        self.assertIn("time.sleep(0.1)", source)
        main_source = inspect.getsource(nodriver_worker.main)
        self.assertIn("acquire_worker_lifetime_lock()", main_source)

    def test_persistent_worker_waits_for_brief_lock_handover(self):
        with (
            patch.object(nodriver_worker.os, "open", return_value=123),
            patch.object(
                nodriver_worker.fcntl,
                "flock",
                side_effect=[BlockingIOError(), None],
            ) as flock,
            patch.object(nodriver_worker.os, "ftruncate"),
            patch.object(nodriver_worker.os, "write"),
            patch.object(nodriver_worker.time, "sleep") as sleep,
        ):
            fd = nodriver_worker.acquire_worker_lifetime_lock(wait_timeout=1.0)

        self.assertEqual(fd, 123)
        self.assertEqual(flock.call_count, 2)
        sleep.assert_called_once_with(0.1)

    def test_packaging_generates_final_release_hash_manifest(self):
        source = (
            Path(__file__).parents[1]
            / "scripts/build_and_package.sh"
        ).read_text()
        self.assertIn("--release-output", source)
        self.assertIn("--packaged-app", source)
        self.assertIn("--installed-app", source)

    def test_partial_council_succeeds_when_one_provider_completes(self):
        providers = ["chatgpt", "claude", "grok"]
        states = {
            "chatgpt": {"ok": True, "status": "success"},
            "claude": {"ok": False, "status": "login_required"},
            "grok": {"ok": False, "status": "error"},
        }
        self.assertEqual(
            nodriver_worker.ready_provider_ids(
                providers,
                {
                    "chatgpt": {"status": "ready"},
                    "claude": {"status": "login_required"},
                    "grok": {"status": "error"},
                },
            ),
            ["chatgpt"],
        )
        self.assertEqual(
            nodriver_worker.council_outcome(providers, states),
            (True, "partial_success"),
        )


class ConcurrentProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_preflight_does_not_block_ready_provider(self):
        command = AutomationCommand(
            command="run_prompt_session",
            provider="",
            prompt="test",
            requiresApproval=False,
            providers=["ready", "blocked"],
            sessionId="failure-isolation-test",
            promptNodeId="failure-isolation-test",
        )

        async def preflight(_browser, provider, _session_id, _semaphore):
            if provider == "ready":
                return (
                    {"provider": provider, "status": "ready", "ok": False},
                    {"provider": provider, "rule": {}, "tab": object(), "input": object()},
                )
            return (
                {
                    "provider": provider,
                    "status": "login_required",
                    "ok": False,
                    "reason": "login_required",
                    "error": "Login required",
                },
                None,
            )

        captured = []

        async def capture(context, _prompt, _session_id, states, _semaphore):
            captured.append(context["provider"])
            states[context["provider"]].update(
                ok=True,
                status="success",
                text="answer",
                newTurnVerified=True,
            )
            return states[context["provider"]]

        with (
            patch.object(nodriver_worker, "get_browser", AsyncMock(return_value=object())),
            patch.object(nodriver_worker, "preflight_provider", side_effect=preflight),
            patch.object(nodriver_worker, "capture_submitted_provider", side_effect=capture),
        ):
            result = await nodriver_worker.handle_prompt_session(command)

        self.assertEqual(captured, ["ready"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "partial_success")
        self.assertEqual(result["providers"]["blocked"]["status"], "login_required")

    async def test_continue_session_executes_only_requested_provider(self):
        command = AutomationCommand(
            command="continue_prompt_session",
            provider="claude",
            prompt="retry",
            requiresApproval=False,
            providers=["claude"],
            sessionId="targeted-retry-test",
            promptNodeId="original-node",
        )
        preflighted = []
        captured = []

        async def preflight(_browser, provider, _session_id, _semaphore):
            preflighted.append(provider)
            return (
                {"provider": provider, "status": "ready", "ok": False},
                {"provider": provider, "rule": {}, "tab": object(), "input": object()},
            )

        async def capture(context, _prompt, _session_id, states, _semaphore):
            captured.append(context["provider"])
            states[context["provider"]].update(
                ok=True,
                status="success",
                text="retried",
                newTurnVerified=True,
            )
            return states[context["provider"]]

        with (
            patch.object(nodriver_worker, "get_browser", AsyncMock(return_value=object())),
            patch.object(nodriver_worker, "preflight_provider", side_effect=preflight),
            patch.object(nodriver_worker, "capture_submitted_provider", side_effect=capture),
        ):
            result = await nodriver_worker.handle_prompt_session(command)

        self.assertEqual(preflighted, ["claude"])
        self.assertEqual(captured, ["claude"])
        self.assertEqual(set(result["providers"]), {"claude"})

    async def test_ready_provider_submits_before_slow_preflight_finishes(self):
        command = AutomationCommand(
            command="run_prompt_session",
            provider="",
            prompt="test",
            requiresApproval=False,
            providers=["fast", "slow"],
            sessionId="pipeline-test",
            promptNodeId="pipeline-test",
        )
        order = []

        async def preflight(_browser, provider, _session_id, _semaphore):
            if provider == "slow":
                await asyncio.sleep(0.05)
            order.append(f"preflight:{provider}")
            return (
                {"provider": provider, "status": "ready", "ok": False},
                {"provider": provider, "rule": {}, "tab": object(), "input": object()},
            )

        async def capture(context, _prompt, _session_id, states, _semaphore):
            order.append(f"capture:{context['provider']}")
            states[context["provider"]].update(ok=True, status="success", text="a")
            return states[context["provider"]]

        with (
            patch.object(nodriver_worker, "get_browser", AsyncMock(return_value=object())),
            patch.object(nodriver_worker, "preflight_provider", side_effect=preflight),
            patch.object(nodriver_worker, "capture_submitted_provider", side_effect=capture),
        ):
            result = await nodriver_worker.handle_prompt_session(command)

        self.assertLess(order.index("capture:fast"), order.index("preflight:slow"))
        self.assertTrue(result["ok"])

    async def test_preflight_timeout_is_retried_once(self):
        command = AutomationCommand(
            command="run_prompt_session",
            provider="",
            prompt="test",
            requiresApproval=False,
            providers=["flaky"],
            sessionId="preflight-retry-test",
            promptNodeId="preflight-retry-test",
        )
        attempts = []

        async def preflight(_browser, provider, _session_id, _semaphore):
            attempts.append(provider)
            if len(attempts) == 1:
                return ({"provider": provider, "status": "error", "reason": "preflight_timeout"}, None)
            return (
                {"provider": provider, "status": "ready", "ok": False},
                {"provider": provider, "rule": {}, "tab": object(), "input": object()},
            )

        async def capture(context, _prompt, _session_id, states, _semaphore):
            states[context["provider"]].update(ok=True, status="success", text="a")
            return states[context["provider"]]

        with (
            patch.object(nodriver_worker, "get_browser", AsyncMock(return_value=object())),
            patch.object(nodriver_worker, "preflight_provider", side_effect=preflight),
            patch.object(nodriver_worker, "capture_submitted_provider", side_effect=capture),
        ):
            result = await nodriver_worker.handle_prompt_session(command)

        self.assertEqual(attempts, ["flaky", "flaky"])
        self.assertTrue(result["ok"])

    async def test_timeout_provider_does_not_block_fast_provider(self):
        async def operation(provider):
            if provider == "timeout":
                try:
                    async with asyncio.timeout(0.02):
                        await asyncio.sleep(1.0)
                except TimeoutError:
                    return {"status": "timeout"}
            await asyncio.sleep(0.005 if provider == "fast" else 0.04)
            return {"status": "success"}

        started = time.monotonic()
        results = await nodriver_worker.collect_provider_operations(
            ["slow", "timeout", "fast"],
            operation,
        )
        elapsed = time.monotonic() - started

        self.assertEqual(results[0][0], "fast")
        self.assertEqual(dict(results)["timeout"]["status"], "timeout")
        self.assertEqual(dict(results)["slow"]["status"], "success")
        self.assertLess(elapsed, 0.1)

    async def test_direct_dom_capture_does_not_write_system_clipboard(self):
        with (
            patch.object(
                nodriver_worker,
                "extract_response_text",
                AsyncMock(return_value="Final response"),
            ),
            patch.object(nodriver_worker, "_set_clipboard") as set_clipboard,
        ):
            text, method = await nodriver_worker.extract_response_text_with_fallback(
                object(),
                "chatgpt",
                {},
            )

        self.assertEqual(text, "Final response")
        self.assertEqual(method, "direct_dom")
        set_clipboard.assert_not_called()

    async def test_send_readiness_replaces_multi_second_fixed_delay(self):
        class FakeTab:
            def __init__(self):
                self.probes = 0

            async def evaluate(self, _script):
                self.probes += 1
                return self.probes >= 3

        started = time.monotonic()
        ready = await nodriver_worker.wait_for_send_ready(
            FakeTab(),
            ["#input"],
            ["#send"],
            timeout=1.0,
        )

        self.assertTrue(ready)
        self.assertLess(time.monotonic() - started, 0.5)

    async def test_flock_recovers_immediately_after_owner_exits(self):
        name = "pegasus_test_dead_owner"
        lock_path = f"{tempfile.gettempdir()}/{name}.lock"
        subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import fcntl, os; "
                    f"fd=os.open({lock_path!r}, os.O_CREAT|os.O_RDWR, 0o600); "
                    "fcntl.flock(fd, fcntl.LOCK_EX)"
                ),
            ],
            check=True,
        )

        started = time.monotonic()
        async with nodriver_worker.FileLock(name, timeout=0.5):
            pass
        self.assertLess(time.monotonic() - started, 0.2)


if __name__ == "__main__":
    unittest.main()
