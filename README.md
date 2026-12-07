# TennenAnchor

Closed-loop, state-verified Windows Computer-Use Runtime & MCP Server for AI agents — built on hierarchical EDA and CAD, targeting native desktop applications where accessibility crawlers and blind screenshot clicking fall short.

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0078D6.svg)](https://microsoft.com/windows)
[![MCP Protocol](https://img.shields.io/badge/MCP-JSON--RPC%202.0-8A2BE2.svg)](https://modelcontextprotocol.io)
[![Tests](https://img.shields.io/badge/tests-133%20passed-brightgreen.svg)](tests/)
[![Topologies](https://img.shields.io/badge/EDA-14%20Topologies%20%7C%203--Level%20Hierarchy-00B894.svg)](core/circuit_builder.py)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

![TennenAnchor 3-Level Hierarchical 5-Bit Pipelined ADC Live Demo](assets/demo.gif)

*Synthesized all **14 hierarchical files** (`7` `.asc` schematics across 3 levels, `6` `.asy` symbols, and `1` 3-pane `.plt`) cleanly with `CircuitLinter.lint_hierarchy()` (`100/100`, depth `3`, `0` warnings). TennenAnchor then drove **LTspice 26** via pinned App-AST recipes to simulate transient pipelined stages and verify **`SQNR = 31.11 dB` / `ENOB = 4.87 bits`** directly against the `.log` measurement output.*

---

## Verified Showcase Gallery

| 5-Bit Pipelined ADC *(3-Level Hierarchy)* | Type-II PLL Synthesizer *(3-Level Hierarchy)* | Active Twin-T Notch Filter *(AC Bode)* |
| :---: | :---: | :---: |
| ![5-Bit Pipelined ADC Showcase](assets/showcase_adc.png) | ![Type-II PLL Synthesizer Showcase](assets/showcase_pll.png) | ![Active Twin-T Notch Showcase](assets/showcase_notch.png) |
| **14 files (depth 3)** • `CircuitLinter` **100/100**<br>**`SQNR = 31.11 dB` • `ENOB = 4.87 bits`** | **10 files (depth 3)** • `CircuitLinter` **100/100**<br>**`f_out = 400.00 kHz` • `Vctrl = 0.200 V`** | **Q-bootstrapped dual op-amp** • **100/100**<br>**`f0 = 1000.3 Hz` • `Depth = 67.81 dB` • `Q = 2.47`** |

---

## Why "TennenAnchor"?

**TennenAnchor** is designed to anchor AI agents onto deterministic, verified desktop state rather than letting them drift through open-loop screenshot loops. Much like an electrical ground plane provides a low-impedance reference across a system, TennenAnchor grounds computer-use agents in explicit UI state transitions, pinned window handles (`HWND`), and physical artifact verification.

Forged on Windows automating **LTspice 26** — custom GPU viewports, zero accessibility nodes inside schematic canvases, modal dialogs, `.meas` syntax pitfalls, and out-of-sync in-memory document tabs — the runtime works identically across **any** Windows 10/11 desktop app (Chrome, Notepad, Microsoft Word, CAD, audio DAWs).

---

## The Problem with Open-Loop Agents

Conventional desktop agents run an unconstrained loop of full screenshots and blind coordinate guesses:

$$\text{Agent} \longrightarrow \text{Screenshot (~700 tokens)} \longrightarrow \text{VLM Inference} \longrightarrow \text{Click Coordinate} \longrightarrow \dots$$

On native desktop software, open-loop execution breaks in four predictable ways:

- **Context Exhaustion**: Dumping raw UIA trees or screenshots burns `700–3,200+` tokens per click, saturating context in 10–15 steps.
- **Coordinate & DPI Drift**: Multi-monitor layouts and Per-Monitor v2 scaling (`125%`, `150%`) skew naive click coordinates.
- **Custom Viewport Blindness**: Schematic canvases, waveform plots, and 3D viewports expose zero UIA controls.
- **Stale Working Buffers & Modal Traps**: Native apps do not reload edited files if a tab is already open in memory, and leftover windows (e.g., `SPICE Output Log`) silently steal focus from subsequent commands.

**TennenAnchor** turns open-loop clicking into **state-verified, closed-loop execution**: assert desktop & focus preconditions, run pinned App-AST recipes or Behavior Tree policies, clear stale buffers/dialogs automatically, and validate real output artifacts.

---

## Architecture

```mermaid
flowchart TD
    Agents["External AI Agents (Claude Desktop / Cursor / Antigravity CLI / Local Agent)"]
    Gateway["Protocol Gateway & Dispatcher (mcp_server.py JSON-RPC 2.0 / harness.py CLI)"]

    Perception["Dual-Tier Perception (Win32 UIA sub-35ms / Lanczos 1280px Vision / Per-Monitor v2 DPI)"]
    AstPolicy["App-AST & Policy Engine (State Registry / Pinned Recipes / Behavior Trees / Friction Ledger)"]
    Safety["Safety & Lifecycle (Process Guard / DESKTOP_LOCKED / UniversalDialogResolver / BufferSync)"]
    Eda["Hierarchical EDA & Verification (14 Topologies Depth-3 / CircuitLinter + .meas Lint / .log Parser)"]

    Target["Target OS & Desktop Apps (LTspice 26 / Chrome / Notepad / WinWord / Any HWND)"]

    Agents --> Gateway
    Gateway --> Perception
    Gateway --> AstPolicy
    Gateway --> Safety
    Gateway --> Eda
    Perception --> Target
    AstPolicy --> Target
    Safety --> Target
    Eda --> Target
```

### 1. Dual-Tier Perception
- **Tier 1 (Win32 / UIA)**: Crawls the active foreground window's accessibility tree in **`29.6 ms` median** (`<35 ms`), filtering off-screen/non-interactive clutter into compact IDs (`#1 [Btn "Run"]`) at **~73 tokens/turn**.
- **Tier 2 (Lanczos Visual Escalation)**: Automatically captures a `1280px` Lanczos-downscaled active window image (`desktop_escalate`) only when custom canvases expose zero UIA nodes.

### 2. App-AST Recipes & Declarative Behavior Trees
- **App-AST Profiles (`knowledge/apps/*.json`)**: Model UI state transitions (`empty_workspace` $\to$ `schematic_open` $\to$ `waveform_active`) and collapse 15-step menu/dialog flows (`open_schematic`, `run_simulation`, `plot_trace`) into 1-turn `HWND`-pinned recipes (**~35 tokens**, **`-99.9%` context burn**).
- **Behavior Tree `PolicyEngine` (`policies/`)**: Runs dynamic fallback policies (`chrome_switch_tab`, `terminal_switch_tab`) with self-healing branch re-weighting and zero ad-hoc scripts.

### 3. Hierarchical EDA Synthesis, `CircuitLinter` & Dual Verification
- **Grid-Snapped 3-Level Hierarchical Synthesis**: `core/circuit_builder.py`, `core/hierarchical_circuits.py`, and `core/pipelined_adc_builder.py` emit clean `.asc` + `.asy` + `.plt` sets across **14 topologies**.
- **Static DRC + Hierarchy + SPICE Lint (`CircuitLinter`)**: Checks 8-way rotated pin alignment, floating pins, symbol collisions, recursive `.asy` $\leftrightarrow$ `.asc` port parity (`lint_hierarchy()`), undriven supply rails, shorted 2-pin passives, and LTspice `.meas` syntax/formatting traps (`.options meascplxfmt=cartesian`, nested aggregate calls inside `WHEN`).
- **Dual-Channel Verification**: Never trusts DRC `100/100` alone — parses `.log` `.meas` scalars (`ENOB_BITS`, `SQNR_DB`, `f_vco_meas`, `notch_depth_db`, `fc`) alongside GUI state confirmation.

### 4. Production Runtime Guardrails
- **`BufferSyncManager`**: Tracks on-disk hashes and active window tabs, enforcing `Ctrl+W` discard before reload so LTspice/Word never simulate stale buffers.
- **`UniversalDialogResolver`**: Auto-dismisses unexpected modals and leftover `SPICE Output Log` windows before focus-sensitive actions.
- **`DESKTOP_LOCKED` Pre-Flight & Process Safety Guard**: Fails fast on Windows `LogonUI` lock screens without polluting `knowledge/friction_ledger.json`, and blocks `Alt+F4` / close targeting the host terminal tree.

---

## Built-in & 3-Level Hierarchical Circuit Catalog

All **`14`** MCP circuit topologies (`42` DRC-verified schematics indexed in [knowledge/circuit_topology_metadata.json](knowledge/circuit_topology_metadata.json)) support parametric sizing and `app_lint_circuit`:

| Tier | Topologies | Architecture Highlights |
| :--- | :--- | :--- |
| **3-Level Hierarchical** | `pipelined_adc`, `pll_synthesizer`, `instrumentation_afe` | Top coordinator $\to$ functional macro stages $\to$ atomic cells (`th_cell`, PFD/CP, Butterworth AAF) with `.asy` symbols & `.plt` layouts |
| **2-Level Hierarchical** | `hierarchical_filter` | Dual Sallen-Key active filter sub-blocks orchestrated by `top_active_filter.asc` |
| **Flat Analog, Filter & Power** | `twin_t_notch`, `wien_bridge_oscillator`, `bandpass_filter`, `sallen_key_hpf`, `rc_filter`, `buck_boost`, `cmos_ota`, `small_signal_ota`, `voltage_reference`, `bjt_amplifier` | Q-bootstrapped notch, amplitude-stabilized oscillator, MFB bandpass, Butterworth HPF, buck-boost SMPS, CMOS/small-signal OTAs, bandgap reference, BJT CE amp |

Need to scale beyond built-in generators (e.g., an unseen **6-bit Pipelined ADC** or custom active topology)? Load the workspace skill [.agents/skills/eda-hierarchical-design/SKILL.md](.agents/skills/eda-hierarchical-design/SKILL.md).

---

## Benchmark Snapshot

### Perception Latency & 15-Step Context Footprint ($N=25$, Windows 11 Per-Monitor v2 DPI)

| Automation Mode | Median Latency | Per-Turn Tokens | 15-Step Workflow Tokens |
| :--- | :--- | :--- | :--- |
| **Raw Accessibility Tree** | ~450 ms | ~3,200 tokens | 48,000 tokens |
| **Vision (Full Screenshot)** | ~2,200 ms | ~700 tokens | 10,500 tokens |
| **TennenAnchor (Tier 1 UIA)** | **29.6 ms** | **~73 tokens** | **1,050 tokens** *(381 delta)* |
| **TennenAnchor (App-AST Recipe)** | **< 2.5 ms** | **~35 tokens** | **70 tokens (-99.9%)** |

### Multi-Model Scalability & Unseen-Design Generalization (`flash_lite` vs `flash` vs `pro`)

Evaluated across 3 tasks: (1) `rc_filter` warmup, (2) scaling an unseen **6-bit 4-stage Pipelined ADC**, and (3) designing an unseen **Q-bootstrapped Active Twin-T Notch** ($1\text{ kHz}$):

| Dimension | `flash_lite` | `flash` | `pro` |
| :--- | :--- | :--- | :--- |
| **Cold-Start to First MCP Synth (TTFA)** | `29.0s` *(0 MCP calls, CLI bypass)* | **`6.0s`** *(8 MCP calls)* | **`6.0s`** *(18 MCP calls)* |
| **Env & GUI Recovery Discipline** | Bypassed MCP to `LTspice -b` | Clean MCP + lock-screen halt | Full MCP + UIA/Vision modal recovery |
| **Task 2: Unseen 6-Bit Pipelined ADC** | Failed *(simulated 5-bit `4.87 ENOB`)* | **`36.80 dB SQNR` / `5.82 ENOB`** (`100/100`) | **`36.80 dB SQNR` / `5.82 ENOB`** (`100/100`) |
| **Task 3: Unseen Active Twin-T Notch** | Failed *(simulated MFB bandpass)* | Synthesized `100/100`; hit `.meas` bug | **`1000.60 Hz` / `99.98 dB` notch** (`100/100`) |

*See [BENCHMARK.md](BENCHMARK.md) for percentile distributions, token breakdowns, and engineering takeaways.*

---

## Extending to Other Applications

TennenAnchor works on **any** Windows desktop application in two ways:

1. **Zero-Profile Control**: Use `desktop_inspect`, `desktop_step`, `desktop_act`, or `desktop_escalate` directly on the foreground window (`py -3 harness.py inspect --query "Render"`).
2. **1-Turn App-AST Recipes**: Add a lightweight JSON profile in [knowledge/apps/](knowledge/apps/) (`ltspice.json`, `notepad.json`, `winword.json`) to turn multi-click sequences into a single `app_execute_recipe(app, recipe)` call (~35 tokens).

---

## Quickstart

### Installation
```powershell
# Clone repository
git clone https://github.com/holasoylorenz/TennenAnchor.git
cd TennenAnchor

# Standard installation (runtime & MCP server)
py -3 -m pip install -e .

# Developer installation (pytest + live GIF/PNG session recording)
py -3 -m pip install -e .[dev,recording]
```

### Verification & CLI Reference
```powershell
# Run full unit & regression test suite (133 tests, ~6.5s)
py -3 -m pytest -v

# Inspect foreground window (Tier 1 UIA, <35ms)
py -3 harness.py inspect
py -3 harness.py inspect --query "Run"

# Launch or focus an application on winsta0\default
py -3 harness.py launch ltspice

# List App-AST profiles, states, recipes & friction ledger
py -3 harness.py ast --app ltspice
py -3 harness.py struggles --app ltspice

# Execute App-AST recipes (add --record for GIF proof)
py -3 harness.py recipe ltspice open_schematic --params path=outputs/twin_t_notch.asc
py -3 harness.py recipe ltspice run_simulation --record

# Check disk vs GUI working buffer synchronization
py -3 harness.py sync outputs/twin_t_notch.asc --app ltspice

# Run benchmarks or capture GitHub visual assets
py -3 harness.py benchmark --suite all
py -3 scripts/record_github_assets.py
```

---

## MCP Server Configuration

Connect TennenAnchor to Claude Desktop, Cursor, or Antigravity CLI via stdio JSON-RPC 2.0 ([mcp_server.py](mcp_server.py)):

```json
{
  "mcpServers": {
    "tennenanchor": {
      "command": "py",
      "args": ["-3", "C:\\path\\to\\TennenAnchor\\mcp_server.py"]
    }
  }
}
```

### Available MCP Tools

| Tool | Purpose | Primary Arguments |
| :--- | :--- | :--- |
| `desktop_inspect` | Tier 1 Win32/UIA crawl (`<35 ms`). Returns labeled interactive controls (`#ID`, Type, Label, Coords). | `query`, `mode` (`summary` \| `find` \| `all`) |
| `desktop_escalate` | Tier 2 visual fallback (`1280px` Lanczos screenshot) for schematics, canvases, or plots. | `target` (`active_window` \| `full_screen`) |
| `desktop_act` | Actuate mouse clicks, drags, typing, or hotkeys by `#ID`, normalized `[0,1000]`, or image pixel coords. | `action`, `element_id`, `coordinates`, `text`, `keys` |
| `desktop_step` | Composite action: act + `250 ms` UI settle + delta UIA inspection in 1 turn. | Same as `desktop_act` plus `wait_ms` |
| `app_query` | Inspect registered App-AST profiles, UI states, verified recipes, and friction ledger entries. | `app` (optional, e.g. `'ltspice'`) |
| `app_execute_recipe` | Execute pinned `HWND` macro recipe with focus guard, buffer sync, dialog recovery & optional GIF. | `app`, `recipe`, `params`, `record` |
| `app_record_struggle` | Persist unhandled UI states or workarounds into `knowledge/friction_ledger.json`. | `app`, `action`, `symptom`, `resolution` |
| `app_design_circuit` | Synthesize any of **14 DRC-verified LTspice topologies** (flat or 3-level hierarchy) on disk. | `circuit_type`, `params`, `output_path` |
| `app_lint_circuit` | Static DRC + recursive `lint_hierarchy()` `.asy`/`.asc` port parity + undriven rail / shorted passive / `.meas` lint (`0–100`). | `path` |
| `policy_execute` | Execute declarative Behavior Tree desktop policies with dynamic branch re-weighting. | `policy_id`, `params` |

---

## Agent Discoverability & Documentation

- [AGENTS.md](AGENTS.md) — Golden invariants, CLI-to-MCP translation, model-tier rules & LTspice 26 quirks.
- [.agents/skills/eda-hierarchical-design/SKILL.md](.agents/skills/eda-hierarchical-design/SKILL.md) — On-demand blueprint for custom flat and multi-level hierarchical schematics.
- [BENCHMARK.md](BENCHMARK.md) — Perception latency distributions, token budgets, and `flash_lite` vs `flash` vs `pro` generalization results.
- [WALKTHROUGH.md](WALKTHROUGH.md) — Turn-by-turn closed-loop circuit synthesis & `.log` optimization trace.
- [CLAUDE.md](CLAUDE.md) — Concise runtime rules for coding agents.
- [llms.txt](llms.txt) & [llms-full.txt](llms-full.txt) — Machine-readable LLM indexing manifests.

---

## Authors & License

Maintained by **Lorenz Lindbichler** ([@holasoylorenz](https://github.com/holasoylorenz)).  
Released under the [MIT License](LICENSE).
