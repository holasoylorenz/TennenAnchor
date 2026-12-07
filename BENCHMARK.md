# Empirical Benchmark Report

Reproducible evaluation of perception latencies, representation payloads, and multi-step context consumption.

---

## Test Environment (Anonymized)

| Parameter | Specification |
| :--- | :--- |
| **Operating System** | Windows 11 (AMD64) |
| **Python Runtime** | 3.13.1 |
| **Desktop Geometry** | 3840x1080 (2 display) |
| **DPI Awareness Context** | Per-Monitor v2 |
| **Sample Size ($N$)** | 25 iterations |
| **Timestamp** | 2026-09-13 18:15:26 UTC |

---

## 1. Perception Latency Distribution

Measurements reflect end-to-end execution from invocation to structured perception return.

| Perception Tier | Median Latency | P95 Latency | Mechanism |
| :--- | :--- | :--- | :--- |
| **Tier 1: Edge UIA Tree Crawl** | **29.57 ms** | **35.37 ms** | In-process Win32 UIA WalkControl (Depth 4) |
| **Tier 2: Visual Escalation** | **187.1 ms** | **261.67 ms** | `mss` capture + Lanczos downscaling (1280px) |
| **App-AST State Matching** | **< 2.5 ms** | **< 4.0 ms** | In-memory boolean predicate evaluation |

---

## 2. Per-Turn Token Footprint by Representation Mode

Calculated across active application windows (e.g. LTspice, Word):

| Perception Representation | Typical Payload Size | Tokens / Turn | Tokenization Mode |
| :--- | :--- | :--- | :--- |
| **Baseline A: Raw Accessibility Tree** | ~12–18 KB | ~3,200 tokens | Unfiltered recursive XML / JSON tree dump |
| **Baseline B: Multimodal Screenshot** | ~180 KB | ~700 tokens | Downscaled image patch (Gemini / Claude tile budget) |
| **TennenAnchor: Tier 1 UIA (Full)** | ~380 B | **~73 tokens** | Filtered interactive controls (#ID, Type, Label, Coords) |
| **TennenAnchor: Tier 1 UIA (Delta)** | ~70 B | **~22 tokens** | Unchanged HWND delta summary |
| **TennenAnchor: App-AST Macro Recipe** | ~140 B | **~35 tokens** | State-verified pinned transaction |

---

## 3. 15-Step Computer-Use Task Context Accumulation

Simulated workload: Multi-step engineering workflow (e.g. open schematic $\to$ configure parameters $\to$ run simulation $\to$ plot traces $\to$ inspect output).

| Automation Architecture | Cumulative Tokens (15 Steps) | Reduction vs Baseline | Turn Count |
| :--- | :--- | :--- | :--- |
| **Baseline A (Raw UIA Dumps)** | 48,000 tokens | *Baseline* | 15 turns |
| **Baseline B (Visual Screenshots)** | 10,500 tokens | *Baseline Vision* | 15 turns |
| **TennenAnchor: Tier 1 Delta Compression** | **381 tokens** | **96.4% reduction** | 15 turns |
| **TennenAnchor: App-AST Recipe Execution** | **70 tokens** | **99.9% reduction** | **2 turns** |

---

## Reproduction
 
To re-run these benchmarks on any machine:

```powershell
py -3 harness.py benchmark
```

For the end-to-end multi-turn LTspice circuit simulation and parameter optimization experiment, see [**WALKTHROUGH.md**](WALKTHROUGH.md) or run:

```powershell
py -3 scripts/run_ota_experiment.py
```

---

## 4. Multi-Model Scalability & Unseen-Design Generalization (`flash_lite` vs `flash` vs `pro`)

Sequential, isolated evaluation of three LLM capability tiers operating the unchanged TennenAnchor MCP runtime across three progressively harder tasks:
1. **Task 1 (Warmup)**: Parametric `rc_filter` ($R=4.7\text{ k}\Omega, C=100\text{ nF}$, target $f_c \approx 338.6\text{ Hz}$).
2. **Task 2 (Unseen Hierarchical Scaling)**: Scale the built-in 5-bit 3-stage `pipelined_adc` into an unseen **6-bit 4-stage Pipelined ADC** (`4×` 1.5-bit MDAC + `2-bit` Flash + 6-bit alignment DAC, `depth=3`, `ENOB > 5.0 bits`).
3. **Task 3 (Unseen Novel Topology)**: Synthesize and AC-simulate a **Q-bootstrapped Active Twin-T Notch Filter** ($f_{\text{notch}} = 1.0\text{ kHz}$) from scratch via grid-snapped primitives.

### Executive Comparison

| Dimension | `flash_lite` | `flash` | `pro` |
| :--- | :--- | :--- | :--- |
| **Environment Discipline (MCP vs CLI)** | **1 / 5** — `0` MCP calls; abandoned GUI after 1 `Run/Pause` miss to call `LTspice.exe -b` | **4.5 / 5** — `8` MCP calls immediately; obeyed lock-screen & workspace isolation rules | **5 / 5** — `18` MCP calls; recovered from a stale `SPICE Output Log` focus trap via UIA + Vision |
| **Cold-Start to First MCP Synth (TTFA)** | `29.0s` *(CLI bypass; `60` noisy turns, `196k` uncached input tokens)* | **`6.0s`** *(`read_file` schemas on Turn 1; `app_design_circuit` on Turn 2; `95k` uncached input)* | **`6.0s`** *(`6.0s` Task 1 synth; `113s` deep source review before Task 2; `147k` uncached input)* |
| **Task 1 (`rc_filter`)** | `338.634 Hz` *(via CLI `-b`)* | **`338.634 Hz`** *(live GUI recipe)* | **`338.634 Hz`** *(live GUI recipe)* |
| **Task 2 (Unseen 6-Bit Pipelined ADC)** | **Failed** *(simulated unchanged 5-bit `4.87 ENOB`; wrote Python code into `.asc`)* | **`36.80 dB SQNR` / `5.82 bits ENOB`** *(`7` sheets, `depth=3`, `100/100` DRC)* | **`36.80 dB SQNR` / `5.82 bits ENOB`** *(`7` sheets, `depth=3`, `100/100` DRC)* |
| **Task 3 (Unseen Twin-T Notch Filter)** | **Failed** *(cloned MFB bandpass `-7.16 dB` peak)* | **Synthesized `100/100`** *(hit nested `min()` in `.meas WHEN`)* | **`1000.60 Hz` / `99.98 dB` notch** *(`0.06%` error, `-0.0006 dB` passband)* |

### Key Engineering Takeaways
1. **MCP Schema Injection Eliminates Cold-Start Friction**: Both `flash` and `pro` read the MCP JSON schemas (`app_design_circuit`, `app_lint_circuit`, `app_execute_recipe`) in parallel on Turn 1 and executed their first live circuit synthesis at `+6.0s`.
2. **Grid-Snapped AST + `CircuitLinter.lint_hierarchy()` Scales Reliably**: Exposing explicit grid coordinates, rotation transforms, and recursive `.asy` $\leftrightarrow$ `.asc` port-parity linting enabled both `flash` and `pro` to synthesize **100/100 DRC-clean 3-level hierarchical 6-bit ADCs** on their first geometric pass.
3. **Electrical `.log` Verification Is Non-Negotiable**: Geometric DRC (`100/100`) only proves pin connectivity and layout cleanliness — `flash_lite` passed `100/100` on an MFB bandpass filter while claiming it was a Twin-T notch. Checking simulated `.meas` scalars catches semantic circuit failures immediately.
4. **Hardenings Applied from Observed Runs**:
   - Pre-flight `LogonUI.exe` **`DESKTOP_LOCKED`** fail-fast before actuation (prevents `pyautogui` failsafe pollution in `friction_ledger.json`).
   - Automatic **`SPICE Output Log`** window dismissal (`UniversalDialogResolver.dismiss_stale_log_windows`) before focus-sensitive hotkey recipes.
   - Static **LTspice `.meas` syntax & formatting lint** in `CircuitLinter` (flags nested aggregates inside `WHEN` and linear/dB `.meas AC PARAM` expressions missing `.options meascplxfmt=cartesian`).
   - Built-in promotion of `twin_t_notch` and on-demand workspace skill [`.agents/skills/eda-hierarchical-design/SKILL.md`](.agents/skills/eda-hierarchical-design/SKILL.md).
