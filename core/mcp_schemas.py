"""
Canonical MCP Tool Schemas for TennenAnchor.
Defines JSON-RPC 2.0 tool interface specifications for desktop perception, actuation, and domain workflows.
"""

from typing import Any, Dict, List

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "desktop_inspect",
        "description": (
            "Fast Tier 1 Edge AI screen perception (<35ms). Returns active window name, dimensions, "
            "and compact list of interactable UI controls (#ID, Type, Label, Coordinates). "
            "Provide 'query' to filter for specific controls (e.g. 'Save', 'Search')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional search term to filter controls by text/name (e.g. 'File', 'Submit').",
                },
                "mode": {
                    "type": "string",
                    "enum": ["summary", "find", "all"],
                    "default": "summary",
                    "description": "Perception mode. 'summary' returns top interactive controls; 'find' filters by query.",
                },
            },
        },
    },
    {
        "name": "desktop_escalate",
        "description": (
            "Tier 2 Visual Escalation Fallback. Captures an optimized, compressed screenshot (max 1280px) "
            "when Tier 1 finds 0 controls (e.g. custom graphics, canvas, games) or when visual inspection is needed. "
            "Returns image file path, dimensions, and normalized coordinate mapping info."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["active_window", "full_screen"],
                    "default": "active_window",
                    "description": "Target capture area.",
                }
            },
        },
    },
    {
        "name": "desktop_act",
        "description": (
            "Executes mouse or keyboard actions. Target can be specified either via 'element_id' (#ID from desktop_inspect) "
            "OR via 'coordinates' (x, y from desktop_escalate visual screenshot)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["click", "double_click", "right_click", "move", "drag", "scroll", "type", "hotkey", "press_key"],
                    "description": "Action type to execute.",
                },
                "element_id": {
                    "type": "integer",
                    "description": "Target element #ID from latest desktop_inspect result.",
                },
                "coordinates": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "number", "description": "X coordinate."},
                        "y": {"type": "number", "description": "Y coordinate."},
                        "is_normalized": {
                            "type": "boolean",
                            "default": False,
                            "description": "Set True if coordinates are in [0, 1000] space (Gemini vision grounding).",
                        },
                        "is_image_pixels": {
                            "type": "boolean",
                            "default": False,
                            "description": "Set True if coordinates are in downscaled Tier 2 image pixel space.",
                        },
                        "start_x": {"type": "number", "description": "Start X coordinate for 'drag' action."},
                        "start_y": {"type": "number", "description": "Start Y coordinate for 'drag' action."},
                        "end_x": {"type": "number", "description": "End X coordinate for 'drag' action."},
                        "end_y": {"type": "number", "description": "End Y coordinate for 'drag' action."},
                    },
                    "description": "Coordinates for mouse action if element_id is not used (use start_x/start_y/end_x/end_y for 'drag').",
                },
                "text": {
                    "type": "string",
                    "description": "Text to type for 'type' action.",
                },
                "press_enter": {
                    "type": "boolean",
                    "default": False,
                    "description": "Whether to press Enter key after typing text.",
                },
                "keys": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Keys for 'hotkey' action (e.g. ['win', 'r'], ['ctrl', 's']).",
                },
                "key": {
                    "type": "string",
                    "description": "Single key for 'press_key' action (e.g. 'enter', 'esc', 'tab').",
                },
                "scroll_direction": {
                    "type": "string",
                    "enum": ["up", "down"],
                    "default": "down",
                    "description": "Direction for 'scroll' action.",
                },
                "scroll_clicks": {
                    "type": "integer",
                    "default": 3,
                    "description": "Number of scroll clicks.",
                },
            },
        },
    },
    {
        "name": "desktop_step",
        "description": (
            "Composite Power Tool: Executes an action, waits 250ms for UI transition, and automatically returns "
            "the updated foreground window status in a single turn. Cuts multi-step token consumption in half."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["click", "double_click", "right_click", "type", "hotkey", "press_key"],
                    "description": "Action type to perform.",
                },
                "element_id": {"type": "integer", "description": "Element #ID to target."},
                "coordinates": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "number", "description": "X coordinate."},
                        "y": {"type": "number", "description": "Y coordinate."},
                        "is_normalized": {
                            "type": "boolean",
                            "default": False,
                            "description": "Set True if coordinates are in [0, 1000] space.",
                        },
                        "is_image_pixels": {
                            "type": "boolean",
                            "default": False,
                            "description": "Set True if coordinates are in downscaled Tier 2 image pixel space.",
                        },
                    },
                    "description": "Coordinates for mouse action if element_id is not used.",
                },
                "text": {"type": "string", "description": "Text to type."},
                "press_enter": {"type": "boolean", "default": False},
                "keys": {"type": "array", "items": {"type": "string"}},
                "key": {"type": "string"},
                "wait_ms": {"type": "integer", "default": 250, "description": "Wait time in ms for UI to settle."},
            },
        },
    },
    {
        "name": "app_query",
        "description": (
            "Queries the App-AST profile for a desktop application (e.g. 'ltspice', 'winword'). "
            "Returns recognized UI states, verified macro action recipes, domain hints, and top logged struggles."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "app": {
                    "type": "string",
                    "description": "Application ID to inspect (e.g. 'ltspice'). Omit to list all registered applications.",
                },
            },
        },
    },
    {
        "name": "app_execute_recipe",
        "description": (
            "Executes a pre-compiled, verified App-AST macro recipe in a single turn. "
            "Drastically cuts token consumption and enforces pre- and post-condition checks."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["app", "recipe"],
            "properties": {
                "app": {
                    "type": "string",
                    "description": "Application ID (e.g. 'ltspice').",
                },
                "recipe": {
                    "type": "string",
                    "description": "Recipe ID to execute (e.g. 'open_schematic', 'run_simulation').",
                },
                "params": {
                    "type": "object",
                    "description": "Key-value parameters for the recipe (e.g. {'path': 'C:/path/file.asc'}).",
                },
                "record": {
                    "type": "boolean",
                    "description": "Optional flag to record window-scoped animated GIF visual proof.",
                },
            },
        },
    },
    {
        "name": "app_record_struggle",
        "description": (
            "Records an operational friction point or quirk into the persistent struggle ledger for future self-refinement."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["app", "action", "symptom"],
            "properties": {
                "app": {"type": "string", "description": "Application ID."},
                "action": {"type": "string", "description": "Action attempted."},
                "symptom": {"type": "string", "description": "Failure symptom or unhandled state."},
                "resolution": {"type": "string", "description": "Resolution or workaround discovered."},
                "refinement": {"type": "string", "description": "Refinement suggestion for AST or prompts."},
                "category": {
                    "type": "string",
                    "enum": ["EXECUTION_ERROR", "STATE_MISMATCH", "UNRESPONSIVE_MECHANISM", "AGENT_FRICTION"],
                    "default": "AGENT_FRICTION",
                },
                "severity": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                    "default": "medium",
                },
            },
        },
    },
    {
        "name": "app_design_circuit",
        "description": (
            "Synthesizes an LTspice schematic (.asc) with DRC-verified orthogonal layout, "
            "planar feedback routing, and simulation directives. "
            "Supports 'bandpass_filter', 'sallen_key_hpf', 'rc_filter', 'buck_boost', 'cmos_ota', 'small_signal_ota', "
            "'voltage_reference', 'bjt_amplifier', 'wien_bridge_oscillator', 'twin_t_notch', 'hierarchical_filter', "
            "'pll_synthesizer' (3-level hierarchical Type-II PLL), 'instrumentation_afe' "
            "(3-level hierarchical 3-op-amp INA + Butterworth AAF), and 'pipelined_adc' "
            "(3-level hierarchical 5-bit 3x 1.5-bit/stage + 2-bit flash pipelined ADC)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "circuit_type": {
                    "type": "string",
                    "enum": [
                        "bandpass_filter",
                        "sallen_key_hpf",
                        "rc_filter",
                        "buck_boost",
                        "cmos_ota",
                        "small_signal_ota",
                        "voltage_reference",
                        "bjt_amplifier",
                        "wien_bridge_oscillator",
                        "twin_t_notch",
                        "hierarchical_filter",
                        "pll_synthesizer",
                        "instrumentation_afe",
                        "pipelined_adc",
                    ],
                    "default": "bandpass_filter",
                    "description": "Circuit topology type to synthesize.",
                },
                "params": {
                    "type": "object",
                    "description": "Optional component parameters (e.g. {'f0_khz': 1.0, 'q': 2.0}).",
                },
                "output_path": {
                    "type": "string",
                    "description": "Destination file path for the .asc schematic (default: 'outputs/<circuit_type>.asc').",
                },
            },
        },
    },
    {
        "name": "app_lint_circuit",
        "description": (
            "Validates an LTspice schematic (.asc) file for physical design rules: "
            "identifies floating/unconnected component pins, detects component collisions, "
            "and computes an overall layout cleanliness score (0 to 100)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["path"],
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Path to the .asc schematic file to validate.",
                },
            },
        },
    },
    {
        "name": "policy_execute",
        "description": (
            "Executes an abstract Behavior Tree policy (e.g. 'chrome_switch_tab', 'terminal_switch_tab') "
            "with dynamic fallback branching, self-healing branch weighting, and zero ad-hoc script writing."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["policy_id"],
            "properties": {
                "policy_id": {
                    "type": "string",
                    "description": "The ID of the policy to execute (e.g. 'chrome_switch_tab', 'terminal_switch_tab').",
                },
                "params": {
                    "type": "object",
                    "description": "Optional parameters (e.g. {'index': 2}).",
                },
            },
        },
    },
]
