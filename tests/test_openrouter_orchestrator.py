"""
Unit tests for OpenRouter Method-Driven Client & Orchestrator.
Mocks HTTP transport to verify token budgeting, cost estimation, and structured dispatch offline.
"""

import io
import json
from unittest.mock import MagicMock, patch
import pytest

from tennenanchor.agent.openrouter_client import OpenRouterClient
from tennenanchor.agent.orchestrator import MethodOrchestrator


def _make_mock_http_response(payload: dict) -> MagicMock:
    """Creates a mock urllib HTTP response object."""
    mock_resp = MagicMock()
    body_bytes = json.dumps(payload).encode("utf-8")
    mock_resp.read.return_value = body_bytes
    mock_resp.__enter__.return_value = mock_resp
    return mock_resp


def test_openrouter_client_unconfigured():
    client = OpenRouterClient(api_key="")
    assert not client.is_configured()
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY is not set"):
        client.plan_eda_goal("design an rc filter")


def test_openrouter_client_plan_eda_goal_success():
    client = OpenRouterClient(api_key="sk-or-mock-test-key", model="google/gemini-2.5-flash")
    assert client.is_configured()

    mock_llm_response = {
        "choices": [
            {
                "message": {
                    "content": json.dumps({
                        "circuit_type": "rc_filter",
                        "params": {"r_kohm": 15, "c_nf": 47},
                        "output_path": "outputs/test_rc.asc",
                        "run_simulation": True,
                        "plot_trace": "V(vout)",
                        "reasoning": "Low-pass filter with 225Hz cutoff.",
                    })
                }
            }
        ],
        "usage": {
            "prompt_tokens": 280,
            "completion_tokens": 65,
        },
    }

    with patch("urllib.request.urlopen", return_value=_make_mock_http_response(mock_llm_response)):
        plan = client.plan_eda_goal("design an rc filter with 15k and 47nF")

    assert plan["circuit_type"] == "rc_filter"
    assert plan["params"]["r_kohm"] == 15
    assert plan["params"]["c_nf"] == 47
    assert plan["output_path"] == "outputs/test_rc.asc"

    usage = client.last_usage
    assert usage["prompt_tokens"] == 280
    assert usage["completion_tokens"] == 65
    assert usage["total_tokens"] == 345
    assert usage["estimated_cost_usd"] > 0.0


def test_openrouter_client_triage_failure():
    client = OpenRouterClient(api_key="sk-or-mock-test-key")

    mock_response = {
        "choices": [
            {
                "message": {
                    "content": json.dumps({
                        "selected_action": "click_ok",
                        "confidence": 0.94,
                        "rationale": "Dismiss the modal popup and retry.",
                    })
                }
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }

    with patch("urllib.request.urlopen", return_value=_make_mock_http_response(mock_response)):
        decision = client.triage_failure(
            step_name="run_simulation",
            error_context="Modal dialog: 'Can't open file'",
            available_options=["click_ok", "retry", "abort"],
        )

    assert decision["selected_action"] == "click_ok"
    assert decision["confidence"] == 0.94


def test_method_orchestrator_end_to_end_mock(tmp_path):
    client = OpenRouterClient(api_key="sk-or-mock-test-key")
    out_asc = tmp_path / "test_orchestrator_rc.asc"
    mock_plan = {
        "circuit_type": "rc_filter",
        "params": {"r_kohm": 10, "c_nf": 100},
        "output_path": str(out_asc),
        "run_simulation": False,
    }

    mock_runner = MagicMock()
    mock_tracker = MagicMock()

    orchestrator = MethodOrchestrator(client=client, tracker=mock_tracker, runner=mock_runner)

    with patch.object(client, "plan_eda_goal", return_value=mock_plan):
        client.last_usage = {"model": "google/gemini-2.5-flash", "total_tokens": 320, "estimated_cost_usd": 0.00003}
        res = orchestrator.run_goal("design a simple 10k 100n rc filter")

    assert res["status"] == "completed"
    assert out_asc.exists()
    assert res["tokens"]["total_tokens"] == 320
    assert res["cost_usd"] == 0.00003
    assert len(res["steps"]) == 2  # design and lint (simulation was False)
    assert res["steps"][0]["step"] == "design_circuit"
    assert res["steps"][1]["step"] == "lint_circuit"


