# Pegasus Hidden-Headed Browser Validation

Date: 17 July 2026

## Verdict

`HIDDEN_HEADED` proves the provider-behaviour hypothesis but does not pass the
literal invisibility gate. Normal headed Chrome preserves ChatGPT and Claude
behaviour, but macOS clamps a full-size off-screen window so that a recoverable
40-pixel edge remains on the display.

The implementation starts the dedicated profile with no startup window, creates
the first normal 1280 x 800 headed window while the application is temporarily
hidden, moves only windows owned by the exact Pegasus Chrome process off-screen,
then unhides the application. Chrome remains headed during provider execution.

The practical-default gate is not met. In addition to the exposed window edge,
only four of seven providers completed the all-provider short run. Gemini and
Z.ai reached their existing strict timeouts, and DeepSeek retained its known
submission-verification failure. The default therefore remains
`VISIBLE_DIAGNOSTIC`.

## Live results

One persistent worker and one dedicated Chrome process were used.

| Provider | Short marker run | Longer Markdown run | Capability decision |
| --- | --- | --- | --- |
| ChatGPT | Pass, 59 characters, marker present | Pass, 4,047 characters, marker present | Hidden-headed candidate |
| Claude | Pass, 153 characters, marker present | Pass, 3,934 characters, marker present | Hidden-headed candidate |
| Gemini | Strict 120 second timeout | Not repeated | Adapter/final-state investigation required |
| Grok | Pass, 85 characters, marker present | Not repeated | Hidden-headed candidate |
| DeepSeek | `send_verification_failed` | Not repeated | Fix submission before mode acceptance |
| Kimi | Pass, 74 characters, marker present | Not repeated | Hidden-headed candidate |
| Z.ai | Strict 90 second timeout | Not repeated | Adapter/final-state investigation required |

The longer prompt requested approximately 600 words, four Markdown headings, a
fenced code block, and the exact final marker. Both ChatGPT and Claude returned
the full marker through the same worker after the seven-provider command.

## Window and focus evidence

- Chrome launch used LaunchServices background activation and
  `--no-startup-window`.
- The first headed window was created through CDP with `focus=false`.
- Off-screen movement targets only the Chrome main process whose command line
  contains the exact Pegasus profile.
- Monitored frontmost applications were only `Brave Browser` and `Pegasus`.
- Samples with Google Chrome frontmost during provider execution: `0`.
- Pegasus was activated while generation continued, then minimised; results
  still completed.
- Screenshots captured while Pegasus or Brave covered the recoverable edge
  contained no Chrome overlay:
  `/tmp/pegasus-hidden-headed-frontmost.png` and
  `/tmp/pegasus-hidden-headed-minimised.png`.
- Direct Accessibility sampling found the headed window at `x=-1240` with width
  `1280`, leaving a 40-pixel recoverable edge. A later reveal/re-hide screenshot
  confirmed that the attempted cross-process opacity experiment was ineffective;
  that experiment was removed from the code.

## Acceptance gate

| Gate | Result |
| --- | --- |
| Zero visually exposed dedicated Chrome windows | Fail: macOS retains a 40-pixel recoverable edge |
| Zero Chrome focus changes during provider execution | Pass |
| ChatGPT without Cloudflare verification | Pass |
| Claude without Cloudflare verification | Pass |
| Pegasus frontmost or minimised during generation | Pass |
| Duplicate submissions | Pass; prompt echo and new-turn checks passed |
| Full final output | Pass for successful providers; marker required |
| Immediate diagnostic reveal and re-hide | Pass; same process and profile |
| Only dedicated Pegasus Chrome affected | Pass by PID, command line, profile path and window ownership |
| One hidden-headed process across all seven | Partial, 4/7 completed |
| Ten successful trials per provider | Not run |

## Failure fixtures

Sanitised fixtures from the all-provider command:

- `/var/folders/gj/mjswd0x57cd_q6q5tvsfjxrr0000gn/T/Pegasus/Fixtures/all-seven-short-85772eeb/gemini`
- `/var/folders/gj/mjswd0x57cd_q6q5tvsfjxrr0000gn/T/Pegasus/Fixtures/all-seven-short-85772eeb/deepseek`
- `/var/folders/gj/mjswd0x57cd_q6q5tvsfjxrr0000gn/T/Pegasus/Fixtures/all-seven-short-85772eeb/zai`

Each fixture contains the screenshot, outer HTML, selector/state probe, timeline,
worker diagnostics and extracted result. Fixture capture does not read cookies,
local storage, authentication headers, passwords or the Chrome profile.

## Recommendation

Keep `VISIBLE_DIAGNOSTIC` as the default. Do not present the current
`HIDDEN_HEADED` mode as invisible; retain it only as an explicit off-screen
experiment. The next technically honest route to zero visible windows is a
dedicated macOS graphical user session running headed Chrome. Separately, close
the Gemini, DeepSeek and Z.ai adapter failures and require at least ten
successful trials per supported provider. `HEADLESS_EXPERIMENTAL` should remain
provider-specific and should not be used for ChatGPT or Claude.
