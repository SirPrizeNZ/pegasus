# Pegasus

![Pegasus stacked logo](logo/04_mac_app/pegasus_mac_lockup_stacked_white_2048w.png)

Pegasus is a premium, native macOS desktop application designed to orchestrate and run parallel, tree-based automation queries across multiple web-based AI platforms simultaneously. 

By interacting directly with web chat interfaces, Pegasus enables creators, engineers, and researchers to send prompts, wait for generation checkpoints, and harvest outputs concurrently in a highly visual, Figma-like canvas interface.

---

## Key Features

### 1. Split-Workspace UI
Pegasus features a vertically-split layout optimized for deep workspace productivity:
* **Left Column**: Features a drag-resizable output reader and an input box. The input box floats as a card with rounded corners over a smooth 80px gradient fade, ensuring text content scrolls beneath the interface with zero layout interference.
* **Right Column**: The **Infinite Flow Canvas**, where prompt nodes and provider responses are mapped out in a visual, node-based tree.

### 2. Figma-Like Flowchart Canvas
* **Trackpad Navigation**: Intercepts trackpad scroll wheel events directly for smooth panning across the infinite canvas.
* **Bezier Path Connections**: Parent prompts and child responses are connected via dynamic bezier paths showing solid/dashed stroke styles indicating execution status.
* **Coordinate Conversion**: Tracks global screen coordinates of active views dynamically for fluid, lag-free rendering.

### 3. Golden Parallax Branding
* When starting a new session, the Pegasus empty workspace page features a large, gold-masked brand lockup.
* By converting window position coordinates to screen-space coordinates in real-time, the golden background under the logo remains completely stationary relative to the user's physical screen, creating a striking "window cut" parallax effect when the application window is dragged or moved.

### 4. Direct Browser CDP Keystroke Injection
* Integrates directly with Chromium's Remote Debugging Port (`9222`) via custom CDP interactions in `nodriver_worker.py`.
* Bypasses OS window activation requirements, allowing the user to work in other applications without losing keyboard focus or causing typing interference during automated input loops.

---

## App Interface Preview

### Main Layout & Resizable Workspace Split
![Workspace Split](screenshots/workspace_split.png)

### Panning Node Tree & Connected Prompts
![Flow Chart Canvas](screenshots/flow_chart_canvas.png)

### Rounded Floating Input Field
![Input Field Rounded](screenshots/input_field_rounded.png)

---

## Technical Stack
* **Frontend**: Native macOS app built using SwiftUI.
* **Automation Backend**: Python 3 worker utilizing the `nodriver` Chrome Remote Debugging library.
* **Styles**: Hex-coded custom dark-mode token palette.
* **Build System**: Custom bash-based toolchain script (`scripts/build_and_package.sh`) to bundle binary resources, worker rules, and build compiled release DMG images.

---

## Local Development & Compilation

### Requirements
* macOS (tested on macOS 14+)
* Xcode CLI Tools (`swiftc` compiler)
* Python 3.10+ (with dependencies in `.venv` installed)

### Bundle & Build Release DMG
To compile swift sources, copy asset rules, and package the final app into a distribution disk image, run:
```bash
bash scripts/build_and_package.sh
```
The compiled disk image will be built at: `build/release/Pegasus.dmg` (Pegasus app bundle).

---

## Authors & License
Developed for high-fidelity native webchat automation. Proprietary and confidential.
