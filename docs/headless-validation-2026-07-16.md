# Pegasus Headless Browser Validation

Date: 16-17 July 2026

## Verdict

`HEADLESS_NORMAL` is implemented but is not production-ready and must not become the default.

Headless Chrome itself remained invisible in every monitored run:

- dedicated Chrome window count: `0`
- samples with Google Chrome frontmost: `0`
- profile: `~/Library/Application Support/CouncilClipboard/ChromeProfile`
- Chrome mode: `--headless=new`

Provider parity did not pass. Cloudflare blocked ChatGPT and Claude, Gemini remained
busy after rendering the requested marker, DeepSeek could not verify submission,
and Kimi and Z.ai were intermittent. Grok completed the full scenario suite but
has not reached ten consecutive successful trials.

## Provider results

| Provider | Visible diagnostic | Headless normal | Capability decision |
| --- | --- | --- | --- |
| ChatGPT | Short, long, Markdown and first consecutive command passed. Second consecutive command timed out. Interrupted generation was rejected. | Cloudflare security verification prevented preflight. | Visible diagnostic only. |
| Claude | Short, long, Markdown and both consecutive commands passed. | Cloudflare security verification prevented preflight. | Visible diagnostic only. |
| Gemini | Short, Markdown and both consecutive commands passed. Long response timed out. | Signed-in page loaded and rendered the marker, but stayed `aria-busy=true` until timeout. | Visible diagnostic only. |
| Grok | Short, long and both consecutive commands passed. One Markdown preflight timed out. | Short, 9,129-character long answer, Markdown/code content and both consecutive commands passed. | Experimental Headless candidate; fewer than ten trials. |
| DeepSeek | Composer found, but submission verification repeatedly failed. | Same submission-verification failure. | Unsupported pending adapter repair. |
| Kimi | Short, Markdown and both consecutive commands passed. Long preflight timed out. | Short, 7,774-character long answer, Markdown/code content and both consecutive commands passed, followed by a later composer failure. | Headless-capable but intermittent. |
| Z.ai | Short, Markdown and second consecutive command passed. Long timed out; first consecutive prompt produced a complete refusal without the marker. | Markdown and both consecutive commands passed after final-state repair. Short and long runs were intermittent. | Headless-capable but intermittent. |

## ChatGPT state classification

| State | Result |
| --- | --- |
| Ordinary chat streaming | Active controls detected; not accepted as final. |
| Ordinary chat final | Positive Copy response action required; full marker captured. |
| Blank assistant turn | Bounded timeout; no text accepted. |
| Reasoning pause | Quiet text fallback disabled; not accepted. |
| Canvas opening | Previously captured Canvas fixture classified separately from normal chat. |
| Canvas streaming | No ordinary-chat final action; not accepted. |
| Canvas final | Not demonstrated in this account during this run. Explicit Canvas request stayed in ordinary chat. |
| Interrupted generation | Live Stop answering click produced a bounded timeout and no captured partial text. |

## Acceptance gate

| Gate | Result |
| --- | --- |
| Zero visible Headless windows | Pass |
| Zero Chrome focus stealing | Pass |
| Existing regression tests | Pass, 26/26 |
| Signed-in profile retained | Partial: cookies persisted, but provider security checks blocked some sites |
| Duplicate submissions | Pass in inspected timelines; one `prompt_sent` per provider/run |
| No incomplete response accepted | Pass after disabling quiet fallback and repairing Z.ai final-state scope |
| Provider failure isolation | Pass |
| Two commands through one persistent worker | Pass for Grok, Kimi and Z.ai |
| Marker in Headless output | Partial |
| Headed/headless provider parity | Fail |
| Ten successful Headless trials per provider | Fail |

## Evidence

Live run summaries:

- `/tmp/PegasusHeadlessValidation/all-providers-headless-short-strict/result.json`
- `/tmp/PegasusHeadlessValidation/grok-zai-headless-suite/results.json`
- `/tmp/PegasusHeadlessValidation/kimi-zai-headless-suite/results.json`
- `/tmp/PegasusHeadlessValidation/all-providers-visible-suite/results.json`
- `/tmp/PegasusHeadlessValidation/chatgpt-visible-interrupted-confirmed/result.json`

Sanitised fixtures:

- `/var/folders/gj/mjswd0x57cd_q6q5tvsfjxrr0000gn/T/Pegasus/Fixtures/headless-all-short-strict-20260716`
- `/var/folders/gj/mjswd0x57cd_q6q5tvsfjxrr0000gn/T/Pegasus/Fixtures/visible-chatgpt-interrupted-confirmed-20260716`

Fixtures contain outer HTML, selector/state probes, screenshots where Chrome
provided one, timelines, bounded worker diagnostics, and extracted results.
They do not read or save cookies, local storage, authentication headers,
passwords, or the Chrome profile.
