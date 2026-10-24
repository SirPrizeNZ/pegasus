import inspect
import json
import unittest
from pathlib import Path

from automation import nodriver_worker
from automation.nodriver_worker import ResponseCompletionTracker


class ResponseCompletionTrackerTests(unittest.TestCase):
    def test_all_provider_preflight_allows_slow_concurrent_page_navigation(self):
        self.assertEqual(nodriver_worker.PREFLIGHT_TIMEOUT, 60.0)

    def test_zai_long_generation_has_bounded_extended_deadline(self):
        self.assertEqual(nodriver_worker.PROVIDER_TIMEOUTS["zai"], 180.0)

    def test_qwen_timeout(self):
        self.assertEqual(nodriver_worker.PROVIDER_TIMEOUTS["qwen"], 120.0)

    def test_qwen_rule_file_parsable(self):
        rule = json.loads(
            (
                Path(__file__).parent
                / "providers"
                / "qwen.rule.json"
            ).read_text()
        )
        self.assertEqual(rule["provider"], "qwen")

    def test_qwen_rule_uses_live_scoped_dom_contracts(self):
        rule = json.loads(
            (
                Path(__file__).parent
                / "providers"
                / "qwen.rule.json"
            ).read_text()
        )
        self.assertEqual(rule["version"], 3)
        self.assertEqual(rule["input"]["selectors"][0], "textarea.message-input-textarea")
        self.assertEqual(rule["send"]["selectors"][0], 'button.send-button[aria-label="Send"]')
        self.assertEqual(
            rule["capture"]["selectors"][0],
            '.qwen-chat-message-assistant .response-message-footer [aria-label="Copy"]',
        )
        self.assertEqual(rule["capture"]["container"], ".qwen-chat-message-assistant")
        self.assertNotIn("button", rule["capture"]["selectors"])

    def test_qwen_is_registered_in_app_and_default_sessions(self):
        root = Path(__file__).parents[1]
        registry = (root / "App/Pegasus/Models/ProviderRegistry.swift").read_text()
        models = (root / "App/Pegasus/Models/CouncilModels.swift").read_text()
        self.assertIn('id: "qwen"', registry)
        self.assertIn('https://chat.qwen.ai/', registry)
        qwen_declaration = registry[registry.index('id: "qwen"'):]
        self.assertIn("enabled: true", qwen_declaration.splitlines()[0])
        self.assertIn('ruleFileName: "qwen.rule.json"', registry)
        self.assertIn("ProviderRegistry.all", models)
        self.assertIn(".filter(\\.enabled)", models)
        self.assertIn(".map(\\.id)", models)

    def test_kimi_uses_kimi_ai_domain(self):
        root = Path(__file__).parents[1]
        registry = (root / "App/Pegasus/Models/ProviderRegistry.swift").read_text()
        self.assertEqual(nodriver_worker.PROVIDER_URLS["kimi"], "https://www.kimi.ai/")
        self.assertIn("https://www.kimi.ai/", registry)
        self.assertNotIn("kimi.com", registry)
        self.assertNotIn("kimi.com", inspect.getsource(nodriver_worker.find_or_open_tab))

    def test_qwen_setup_selects_preferred_model(self):
        self.assertEqual(nodriver_worker.QWEN_PREFERRED_MODEL, "Qwen3.8-Max")
        source = inspect.getsource(nodriver_worker.prepare_provider_composer)
        self.assertIn("select_qwen_model", source)
        self.assertIn('[aria-label="Select Model"]', nodriver_worker.QWEN_MODEL_JS)
        self.assertIn(".wms-trigger__text", nodriver_worker.QWEN_MODEL_JS)

    def test_selector_helpers_do_not_wait_on_each_missing_selector(self):
        # nodriver's select()/select_all() retry for 10s by default, which made
        # every stale selector cost ~10s before the next one was tried.
        for helper in (
            nodriver_worker.wait_for_element,
            nodriver_worker.wait_for_last_element,
            nodriver_worker.count_elements,
        ):
            self.assertIn("timeout=0", inspect.getsource(helper))

    def test_input_lookups_use_composer_fallback(self):
        for fn in (
            nodriver_worker.preflight_provider,
            nodriver_worker.send_prompt_on_loaded_tab,
        ):
            source = inspect.getsource(fn)
            self.assertIn("find_composer(", source)
            self.assertNotIn('wait_for_element(\n                    tab,\n                    get_selectors(rule.get("input"))', source)
        self.assertIn("COMPOSER_MARKER_SELECTOR", inspect.getsource(nodriver_worker.send_prompt_on_loaded_tab))

    def test_qwen_worker_uses_scoped_turn_content(self):
        signature_source = inspect.getsource(nodriver_worker.get_conversation_signature)
        prompt_source = nodriver_worker._get_last_user_text_js("qwen")
        extraction_source = inspect.getsource(nodriver_worker.extract_response_text)
        activity_source = inspect.getsource(nodriver_worker.get_response_activity)
        for source in (signature_source, extraction_source, activity_source):
            self.assertIn(".qwen-chat-message-assistant", source)
        self.assertIn(".qwen-chat-message-user", signature_source)
        self.assertIn(".response-message-content", signature_source)
        self.assertIn(".user-message-content", signature_source)
        self.assertIn(".qwen-chat-message-user", prompt_source)
        self.assertIn(".user-message-content", prompt_source)
        self.assertIn(".response-message-content", extraction_source)
        self.assertIn('.response-message-footer [aria-label="Copy"]', activity_source)

    def test_prompt_echo_can_verify_repeated_identical_zai_prompt(self):
        signature_source = inspect.getsource(
            nodriver_worker.get_conversation_signature
        )
        wait_source = inspect.getsource(
            nodriver_worker.wait_until_user_prompt_appears
        )
        self.assertIn("user_count: users.length", signature_source)
        self.assertIn('new_sig.get("user_count", 0)', wait_source)

    def test_zai_product_popup_is_closed_but_captcha_is_preserved(self):
        rule = json.loads(
            (
                Path(__file__).parent
                / "providers"
                / "zai.rule.json"
            ).read_text()
        )
        actions = {
            item["name"]: item["action"]
            for item in rule["interruptions"]
        }
        self.assertIn("New product launched", rule["dismiss_js"])
        self.assertEqual(
            actions["chat captcha trigger"],
            "pause_or_manual_fallback",
        )
        self.assertEqual(
            actions["subscription/new product overlay"],
            "dismiss_close_button",
        )

    def test_completion_contract_adds_unique_marker_and_strips_it(self):
        submitted, marker, should_strip = nodriver_worker.completion_contract(
            "Explain rainbows.",
            "session-a",
        )
        self.assertIn(marker, submitted)
        self.assertIn("transport metadata", submitted)
        self.assertIn("<USER_REQUEST>", submitted)
        self.assertTrue(should_strip)
        self.assertEqual(
            nodriver_worker.remove_completion_marker(
                f"Complete answer.\n{marker}",
                marker,
            ),
            "Complete answer.",
        )

    def test_existing_controlled_marker_is_preserved(self):
        prompt = "End with PEGASUS_COMPLETE"
        submitted, marker, should_strip = nodriver_worker.completion_contract(
            prompt,
            "session-b",
        )
        self.assertEqual(submitted, prompt)
        self.assertEqual(marker, "PEGASUS_COMPLETE")
        self.assertFalse(should_strip)

    def test_kimi_terminal_provider_error_is_classified(self):
        self.assertEqual(
            nodriver_worker.provider_page_error_reason(
                "kimi",
                "Kimi ran into an issue and had to pause this task. "
                "Task paused due to system peak",
            ),
            "provider_system_peak",
        )

    def test_normal_kimi_response_is_not_a_provider_error(self):
        self.assertIsNone(
            nodriver_worker.provider_page_error_reason(
                "kimi",
                "A complete assistant response. PEGASUS_COMPLETE",
            )
        )

    def test_claude_message_limit_is_classified(self):
        self.assertEqual(
            nodriver_worker.provider_page_error_reason(
                "claude",
                "You've hit your limit for Claude messages. "
                "You hit your 5-hour message limit.",
            ),
            "provider_rate_limited",
        )
        source = inspect.getsource(
            nodriver_worker.get_provider_page_error_reason
        )
        self.assertIn('provider in {"grok", "claude"}', source)

    def test_kimi_preferred_model_matches_current_live_label(self):
        source = inspect.getsource(nodriver_worker.prepare_provider_composer)
        self.assertIn('preferred_model = "K2.6"', source)
        self.assertNotIn('preferred_model = "K2.6 · Fast"', source)

    def test_grok_rate_limit_is_not_treated_as_an_answer(self):
        self.assertEqual(
            nodriver_worker.provider_page_error_reason(
                "grok",
                "4 hours before limit is gone. Upgrade to SuperGrok.",
            ),
            "provider_rate_limited",
        )

    def test_preflight_checks_terminal_provider_state(self):
        source = inspect.getsource(nodriver_worker.preflight_provider)
        self.assertIn("get_provider_page_error_reason", source)
        self.assertIn("return state, None", source)

    def test_intermediate_reasoning_pause_is_not_completion(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=15.0)

        self.assertFalse(tracker.observe("First paragraph", active=False, final_signal=False, now=0.0))
        self.assertFalse(tracker.observe("First paragraph", active=False, final_signal=False, now=7.0))
        self.assertFalse(tracker.observe("First paragraph\nSecond paragraph", active=False, final_signal=False, now=8.0))
        self.assertFalse(tracker.observe("First paragraph\nSecond paragraph", active=False, final_signal=False, now=14.0))

    def test_final_action_requires_a_short_confirming_window(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=15.0)

        self.assertFalse(tracker.observe("Final answer", active=False, final_signal=False, now=0.0))
        self.assertFalse(tracker.observe("Final answer", active=False, final_signal=True, now=1.0))
        self.assertFalse(tracker.observe("Final answer", active=False, final_signal=True, now=2.9))
        self.assertTrue(tracker.observe("Final answer", active=False, final_signal=True, now=3.0))

    def test_active_indicator_resets_completion(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=15.0)

        self.assertFalse(tracker.observe("Answer", active=False, final_signal=True, now=0.0))
        self.assertFalse(tracker.observe("Answer", active=True, final_signal=True, now=3.0))
        self.assertFalse(tracker.observe("Answer", active=False, final_signal=True, now=4.0))
        self.assertTrue(tracker.observe("Answer", active=False, final_signal=True, now=6.0))

    def test_long_quiet_fallback_handles_changed_provider_dom(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=15.0)

        self.assertFalse(tracker.observe("Answer", active=False, final_signal=False, now=0.0))
        self.assertFalse(tracker.observe("Answer", active=False, final_signal=False, now=1.0))
        self.assertTrue(tracker.observe("Answer", active=False, final_signal=False, now=16.0))

    def test_chatgpt_writing_block_cannot_finish_on_quiet_fallback(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=15.0)

        self.assertFalse(
            tracker.observe(
                "Canvas preview fragment",
                active=False,
                final_signal=False,
                now=0.0,
                allow_quiet_fallback=False,
            )
        )
        self.assertFalse(
            tracker.observe(
                "Canvas preview fragment",
                active=False,
                final_signal=False,
                now=30.0,
                allow_quiet_fallback=False,
            )
        )
        self.assertFalse(
            tracker.observe(
                "Canvas preview fragment",
                active=False,
                final_signal=False,
                now=60.0,
                allow_quiet_fallback=False,
            )
        )

    def test_production_quiet_fallback_is_conservative(self):
        # The quiet fallback only rescues a provider whose final-response
        # signal vanished; it must never fire during a short reasoning pause.
        self.assertGreaterEqual(nodriver_worker.QUIET_FALLBACK_STABLE_SECONDS, 30.0)
        self.assertGreaterEqual(
            nodriver_worker.QUIET_FALLBACK_STABLE_SECONDS
            * nodriver_worker.ACTIVE_QUIET_FALLBACK_MULTIPLIER,
            120.0,
        )

    def test_active_generation_survives_long_thinking_pause(self):
        tracker = ResponseCompletionTracker(final_signal_seconds=2.0, quiet_fallback_seconds=30.0)

        self.assertFalse(tracker.observe("Thinking...", active=True, final_signal=False, now=0.0))
        self.assertFalse(tracker.observe("Thinking...", active=True, final_signal=False, now=1.0))
        self.assertFalse(tracker.observe("Thinking...", active=True, final_signal=False, now=90.0))
        self.assertTrue(tracker.observe("Thinking...", active=True, final_signal=False, now=122.0))

    def test_provider_tabs_keep_rendering_when_not_in_front(self):
        # Background tabs and off-screen windows measured 0 animation frames/s
        # without focus emulation, which stalled provider UIs until viewed.
        self.assertIn(
            "set_focus_emulation_enabled(True)",
            inspect.getsource(nodriver_worker.keep_tab_rendering),
        )
        self.assertIn("keep_tab_rendering", inspect.getsource(nodriver_worker.open_provider_tab))
        self.assertIn("keep_tab_rendering", inspect.getsource(nodriver_worker.wake_tab))
        for fn in (nodriver_worker.preflight_provider, nodriver_worker.run_automation_flow):
            source = inspect.getsource(fn)
            self.assertIn("open_provider_tab(", source)
            self.assertNotIn("await find_or_open_tab(", source)

    def test_preflight_wakes_tab_before_giving_up_on_composer(self):
        source = inspect.getsource(nodriver_worker.preflight_provider)
        self.assertIn("EARLY_WAKE_AFTER_SECONDS", source)
        self.assertIn("wake_tab(browser, tab)", source)
        self.assertLess(nodriver_worker.EARLY_WAKE_AFTER_SECONDS, nodriver_worker.PREFLIGHT_TIMEOUT)

    def test_chatgpt_paths_share_one_turn_resolver(self):
        # ChatGPT dropped section[data-testid^="conversation-turn-"]; every
        # path must use the shared resolver that knows the newer layout.
        self.assertIn('[data-chatgpt-search-unit-key$=":assistant"]', nodriver_worker.CHATGPT_TURNS_JS)
        self.assertIn('[data-markdown-text-style="assistant-message"]', nodriver_worker.CHATGPT_TURNS_JS)
        self.assertIn('Rate response', nodriver_worker.CHATGPT_TURNS_JS)
        self.assertIn("chatgptTurns()", nodriver_worker._get_last_user_text_js("chatgpt"))
        for fn in (
            nodriver_worker.get_conversation_signature,
            nodriver_worker.get_response_activity,
            nodriver_worker.extract_response_text,
        ):
            self.assertIn("CHATGPT_TURNS", inspect.getsource(fn))

    def test_kimi_extraction_skips_thinking_trace(self):
        source = inspect.getsource(nodriver_worker.extract_response_text)
        self.assertIn(".thinking-container", source)

    def test_echoed_prompt_is_never_returned_as_answer(self):
        # DeepSeek renders the user turn twice; the old "text between the last
        # two markers" logic returned the user's own prompt as the answer.
        marker = "PEGASUS_COMPLETE_ABC123"
        prompt, _, _ = nodriver_worker.completion_contract("q", "s")
        prompt = prompt.rsplit(" ", 1)[0] + f" {marker}"
        page = f"DeepThink\n{prompt}\n{prompt}\nMessage DeepSeek"
        self.assertEqual(nodriver_worker.marker_bounded_answer(page, marker), "")
        self.assertEqual(nodriver_worker.answer_after_prompt(f"{prompt}\n{prompt}\n", marker), "")
        finished = f"{prompt}\n{prompt}\nReal answer.\n{marker}\nMessage DeepSeek"
        self.assertEqual(nodriver_worker.marker_bounded_answer(finished, marker), "Real answer.")
        self.assertEqual(
            nodriver_worker.answer_after_prompt(finished, marker),
            f"Real answer.\n{marker}",
        )

    def test_claude_and_zai_extraction_drop_ui_prefixes(self):
        source = inspect.getsource(nodriver_worker.extract_response_text)
        self.assertIn(".sr-only", source)
        self.assertIn(".thinking-chain-container", source)

    def test_submission_concurrency_is_bounded(self):
        self.assertGreaterEqual(nodriver_worker.SUBMISSION_CONCURRENCY, 1)
        self.assertLessEqual(nodriver_worker.SUBMISSION_CONCURRENCY, nodriver_worker.PROVIDER_CONCURRENCY)


if __name__ == "__main__":
    unittest.main()
