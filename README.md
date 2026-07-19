<p align="center">
  <img src="logo/04_mac_app/pegasus_mac_lockup_stacked_white_2048w.png" alt="Pegasus logo" width="560">
</p>

<p align="center">
  <strong>A native macOS workbench for running the same prompt across multiple web-based AI assistants, then turning their answers into a branching reasoning tree.</strong>
</p>

<p align="center">
  <a href="#download">Download</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#why-this-exists">Why it exists</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#status">Status</a>
</p>

---

<p align="center">
  <img src="screenshot/8.png" alt="Pegasus multi-model AI workspace" width="100%">
</p>

## What is Pegasus?

Pegasus is an experimental native macOS app for **multi-model prompting**.

Instead of asking one AI model, copying the answer, opening another tab, asking again, losing context, then manually stitching everything together, Pegasus lets you send one prompt to multiple logged-in AI chat providers at once.

It then captures the responses, shows them in a focused reader, and maps the prompt-response structure onto a visual canvas so the session can continue as a tree:

```text
Prompt
├── ChatGPT answer
├── Grok answer
├── Gemini answer
├── Claude answer
├── Z.ai answer
├── Kimi answer
├── DeepSeek answer
├── Qwen answer
└── Follow-up prompt built from selected answers
```

Pegasus is **not an API wrapper**. It works through real browser sessions using your own logged-in accounts.

That is the point, and also the trade-off: it can reach tools that may not share one clean API surface, but it inherits the fragility of web UI automation.

---

## Download

Pegasus is available as a macOS `.dmg` through GitHub Releases.

<p>
  <a href="https://github.com/SirPrizeNZ/pegasus/releases/download/v1.2/Pegasus-v1.2.dmg"><strong>Download Pegasus v1.2 (.dmg)</strong></a>
</p>

Or view the [latest release page](https://github.com/SirPrizeNZ/pegasus/releases/latest).


---

## Screenshots

<table>
  <tr>
    <td><img src="screenshot/1.png" alt="Pegasus start screen"></td>
    <td><img src="screenshot/2.png" alt="Pegasus provider selection"></td>
  </tr>
  <tr>
    <td><img src="screenshot/3.png" alt="Pegasus prompt workspace"></td>
    <td><img src="screenshot/4.png" alt="Pegasus split workspace"></td>
  </tr>
  <tr>
    <td><img src="screenshot/5.png" alt="Pegasus response capture"></td>
    <td><img src="screenshot/6.png" alt="Pegasus canvas view"></td>
  </tr>
  <tr>
    <td><img src="screenshot/7.png" alt="Pegasus branch view"></td>
    <td><img src="screenshot/9.png" alt="Pegasus output reader"></td>
  </tr>
</table>

---

## Why this exists

Most serious AI work is not a single-answer problem.

For complex questions, useful signal often comes from disagreement:

- one model catches what another misses
- one model gives a cleaner structure
- one model is better at code
- one model is better at synthesis
- one model refuses or fails where another continues
- one model produces the seed for a better follow-up prompt

The normal workflow is terrible:

1. open several AI sites
2. paste the same prompt into each one
3. wait manually
4. copy each answer back somewhere else
5. compare them by eye
6. write a follow-up prompt
7. repeat the mess again

Pegasus explores a better pattern:

> Treat multiple AI assistants as a live reasoning panel, not isolated chat tabs.

The goal is stronger thinking loops: compare, branch, select, refine, and continue.

---

## What Pegasus currently does

Pegasus currently supports a supervised workflow for:

- selecting multiple AI providers
- sending one prompt to all selected providers
- capturing each provider response as soon as it finishes
- opening each provider in its own browser tab
- detecting whether a provider succeeded, failed, or stalled
- extracting the latest assistant response
- showing outputs in a native macOS reader
- mapping prompts and responses onto an infinite visual canvas
- selecting which outputs should feed into the next prompt
- continuing the session as a branching reasoning tree

This is useful for:

- research synthesis
- model comparison
- product thinking
- writing and critique
- coding investigation
- prompt iteration
- adversarial review
- “council of models” style reasoning

---

## Provider targets

Pegasus v1.2 currently includes provider rule files for:

- ChatGPT
- Claude
- Gemini
- Grok
- DeepSeek
- Kimi
- Z.ai
- Qwen

Provider support is experimental. These services change their interfaces often, so automation selectors and capture rules can break without warning.

---

## How it works

Pegasus has two main layers:

```text
Pegasus.app
├── SwiftUI macOS interface
│   ├── session sidebar
│   ├── provider picker
│   ├── prompt composer
│   ├── response reader
│   └── visual flow canvas
│
└── automation worker
    ├── Python
    ├── nodriver
    ├── Chrome DevTools Protocol
    └── provider-specific rule files
```

The app sends structured commands to a local Python worker. The worker connects to Chrome through the Chrome DevTools Protocol, uses your existing logged-in browser sessions, inserts prompts into provider web UIs, submits them, waits for generation checkpoints, and attempts to capture the final response.

This means Pegasus does not need provider API keys. It also means it is only as stable as the provider web pages it automates.

---

## Requirements

- macOS 13+
- Google Chrome
- Xcode Command Line Tools
- Python 3.10+
- logged-in accounts for the AI providers you want to use

Python worker dependencies include:

- `nodriver`
- `websockets`
- `mss`
- `pyyaml`
- `pyinstaller`

---

## Build from source

Clone the repo:

```bash
git clone https://github.com/SirPrizeNZ/pegasus.git
cd pegasus
```

Create a Python environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install nodriver websockets mss pyyaml pyinstaller
```

Build and package the app:

```bash
bash scripts/build_and_package.sh
```

The local release build is created at:

```text
build/release/Pegasus-v1.2.dmg
```

The build script may also install the app into:

```text
/Applications/Pegasus.app
```

---

## Important limitations

Pegasus is early experimental software.

Known rough edges:

- provider UIs can change and break automation
- login prompts, captchas, modals, rate limits, and cookie banners may require manual intervention
- a provider can generate an answer but still fail capture
- a provider can submit successfully but return an unusable or refused answer
- long generations may hit timeout or stability-detection limits
- extraction logic may confuse stale output for new output if a provider changes its DOM
- this is currently macOS and Chrome focused
- this is not an official integration with any AI provider

Use Pegasus as a supervised research tool, not unattended infrastructure.

---

## Responsible use

Pegasus is intended for personal productivity, research, and experimentation using accounts you control.

You are responsible for complying with the terms, usage limits, and automation policies of each provider you use.

Pegasus does not bypass authentication, payment, rate limits, or account restrictions.

Pegasus is not affiliated with OpenAI, Anthropic, Google, xAI, DeepSeek, Moonshot AI, Z.ai, or any other AI provider.

---

## Project structure

```text
.
├── App/
│   └── Pegasus/              # SwiftUI macOS app
├── automation/
│   ├── nodriver_worker.py    # Browser automation worker
│   └── providers/            # Provider-specific rule files
├── automation-worker/        # Frozen worker build output
├── logo/                     # App and brand assets
├── screenshot/               # README screenshots
├── scripts/
│   ├── build_and_package.sh  # Build app, freeze worker, create DMG
│   ├── package_dmg.sh
│   └── generate_mac_icon.py
├── council-automation-worker.spec
├── project.yml
└── README.md
```

---

## Status

Pegasus is an alpha-stage experiment.

The core workflow exists. The long-term question is whether multi-model prompting is better represented as a visual reasoning workspace than as a stack of separate chat tabs.

That is the bet.

---

## Author

Built by **SirPrizeNZ**.

---

## Licence

No licence has been provided yet.

Until a licence is added, the code is not open-source by default. All rights are reserved by the author.
