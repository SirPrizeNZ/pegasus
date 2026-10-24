# Pegasus Browser Validation

Date: 17 July 2026

## Current verdict

The provider orchestration and response-completion path are materially repaired,
but no normal headed Chrome mode has yet passed the strict zero-visible-window
gate on this Mac.

`VISIBLE_DIAGNOSTIC` remains the safe default. `HIDDEN_HEADED` is a working
off-screen compatibility mode, but macOS clamps a small recoverable edge of each
Chrome window onto the display. It must therefore remain explicitly
experimental and must not be described as invisible.

The discarded WindowServer-alpha experiment was removed after the private API
reported success without changing the compositor state. Minimising or hiding
the Chrome application was also rejected because pages became hidden and
provider behaviour regressed. No browser fingerprint spoofing, challenge bypass,
or additional display software is used.

BetterDisplay, its command-line tool, and the experimental virtual-display
definition were removed from the machine.

## Working product behaviour

- One persistent NDJSON worker and one dedicated signed-in Chrome profile.
- A process-lifetime lock prevents two workers from controlling that profile.
- The Swift watchdog waits for termination and escalates to `SIGKILL` before a
  replacement worker can start.
- Preflight is isolated per provider; ready providers continue when another
  provider fails.
- Hidden-headed commands reuse the same provider tab and conversation instead
  of destroying and recreating windows.
- Retry submits only to the selected provider.
- Safe cookie, upgrade, onboarding, and dismissible overlays are closed without
  dismissing authentication, CAPTCHA, or security checks.
- Ordinary prompts receive a unique transport completion marker. Pegasus waits
  for the exact marker, strips it from the delivered result, and rejects missing
  markers, prompt echoes, malformed output, and unconfirmed final states.
- DeepSeek and Kimi use native CDP text insertion so framework-owned composer
  state matches the visible DOM.
- Kimi is set to `K2.6 - Fast`; provider system-peak failures are classified.
- Grok account limits are detected during preflight before prompt insertion.

## Live evidence

All runs below used the current signed-in profile and normal headed Chrome.

| Test | Result |
| --- | --- |
| Six-provider short council | ChatGPT, Claude, Gemini, DeepSeek, Kimi, and Z.ai all returned `PEGASUS_COMPLETE` |
| Two consecutive ordinary prompts | ChatGPT and DeepSeek both passed twice through the same worker and tabs; private markers were stripped |
| Targeted retry | ChatGPT alone returned `TARGETED_RETRY_OK` |
| Deliberately broken provider beside ChatGPT | Partial success: ChatGPT returned `ISOLATION_OK`; broken provider returned `rule_not_found` |
| Grok account-limit run | Bounded `provider_rate_limited` preflight error; no prompt inserted |
| Long Markdown/code run | ChatGPT, Claude, Gemini, and DeepSeek passed with full marker-complete output |
| Long Kimi run | Rejected: provider returned corrupted repeated text and omitted the marker |
| Kimi `K3 - Max` long retry | Rejected with positive `provider_system_peak`; `K2.6 - Fast` restored |
| Long Z.ai run | Passed on targeted retry with full marker-complete output under its 180-second independent deadline |
| Repeated identical Z.ai prompt | Passed twice; user-turn count advanced even though the prompt hash was unchanged |

The six-provider short run completed successfully even though Grok was excluded
for its current external account rate limit. A provider failure did not block
the successful providers.

## Browser modes

- `VISIBLE_DIAGNOSTIC`: default; login repair, fixtures, and debugging.
- `HIDDEN_HEADED`: normal Chrome off-screen; strongest provider compatibility,
  but not strictly invisible because of the macOS window clamp.
- `CDP_HIDDEN_EXPERIMENTAL`: zero-window protocol-hidden targets; useful only
  for providers that pass it repeatedly.
- `HEADLESS_EXPERIMENTAL`: retained only for providers that independently pass;
  it does not bypass provider security checks.

## Release recommendation

Do not change the default and do not call the invisible-browser gate complete.
The practical provider engine is now stronger than the previous serial path,
but strict invisibility and the remaining Kimi long-output case still need
closure. Do not create release hashes or claim a production DMG until those
gates pass.
