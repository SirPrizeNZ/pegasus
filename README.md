# Pegasus

<p align="center">
  <img src="logo/04_mac_app/pegasus_mac_lockup_stacked_white_2048w.png" alt="Pegasus stacked logo" width="360">
</p>

**Pegasus is an experimental native macOS app for running structured prompts across multiple web-based AI assistants at once.**

It lets you send the same prompt to several logged-in AI chat providers, collect their responses, compare the outputs side by side, and continue the conversation as a branching tree of prompts and model answers.

Pegasus is not an API wrapper. It works through real browser sessions using your own accounts.

![Pegasus workspace](screenshot/5.png)

---

## Screenshots

![Pegasus screenshot 1](screenshot/1.png)
![Pegasus screenshot 2](screenshot/2.png)
![Pegasus screenshot 3](screenshot/3.png)
![Pegasus screenshot 4](screenshot/4.png)
![Pegasus screenshot 5](screenshot/5.png)
![Pegasus screenshot 6](screenshot/6.png)
![Pegasus screenshot 7](screenshot/7.png)
![Pegasus screenshot 8](screenshot/8.png)
![Pegasus screenshot 9](screenshot/9.png)

---

## Why this exists

Most AI work is still trapped inside one chat tab.

That makes serious comparison hard:

- you ask one model, then manually ask another
- you lose the thread between attempts
- follow-up prompts become messy
- good answers get buried
- model disagreement is hard to inspect
- copying outputs between tools is slow and fragile

Pegasus explores a different workflow:

> Treat multiple AI models as a live reasoning panel, not separate websites.

The goal is to make multi-model prompting feel more like a visual workspace: prompts, branches, responses, retries, and follow-ups all visible in one place.

---

## What Pegasus does

Pegasus currently supports a human-supervised workflow for:

- selecting multiple AI providers
- sending one prompt to all selected providers
- waiting for responses to finish
- extracting the latest assistant response
- displaying outputs in a native macOS reader
- mapping prompts and responses onto a visual node canvas
- selecting which responses should feed into the next prompt
- continuing the session as a tree of reasoning branches

It is designed for research, writing, product thinking, coding investigation, model comparison, and any workflow where disagreement between models is useful.

---

## Current provider targets

Pegasus currently includes provider rule files for:

- ChatGPT
- Claude
- Gemini
- Grok
- DeepSeek
- Kimi
- Z.ai

Provider support is experimental. These services change their web UIs often, so selectors and capture rules can break without warning.

---

## How it works

Pegasus has two main parts:

```text
Pegasus.app
├── SwiftUI macOS interface
│   ├── session sidebar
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

---

## Release build

The release DMG is built at:

```text
build/release/Pegasus.dmg
```

---

## Author

Built by **SirPrizeNZ**.
