"""
Unit tests for LocalLlamaClient and LocalMCPAgent in local_agent.py.
Mocks HTTP transport to verify local model method dispatch and $0 token cost calculation.
"""

import json
from unittest.mock import MagicMock, patch
import pytest

from agent.local_agent import LocalLlamaClient, LocalMCPAgent


def _make_mock_http_response(payload: dict, status: int = 200) -> MagicMock:
    """Creates a mock urllib HTTP response object."""
    mock_resp = MagicMock()
    body_bytes = json.dumps(payload).encode("utf-8")
    mock_resp.read.return_value = body_bytes
    mock_resp.status = status
    mock_resp.__enter__.return_value = mock_resp
    return mock_resp


def test_local_llama_client_is_configured():
    client = LocalLlamaClient()

    # Success case
    with patch("urllib.request.urlopen", return_value=_make_mock_http_response({"data": [{"id": "gemma-4"}]})):
        assert client.is_configured() is True

    # Failure case
    with patch("urllib.request.urlopen", side_effect=Exception("Connection refused")):
        assert client.is_configured() is False


def test_local_llama_client_plan_eda_goal():
    client = LocalLlamaClient()

    mock_llm_response = {
        "choices": [
            {
                "message": {
                    "content": json.dumps({
                        "circuit_type": "sallen_key_hpf",
                        "params": {"r1_kohm": 10, "r2_kohm": 20, "c1_nf": 10, "c2_nf": 10},
                        "output_path": "outputs/local_hpf.asc",
                        "run_simulation": True,
                        "plot_trace": "V(vout)",
                        "reasoning": "Sallen-Key High-Pass Filter with Butterworth response.",
                    })
                }
            }
        ],
        "usage": {
            "prompt_tokens": 310,
            "completion_tokens": 80,
        },
    }

    with patch("urllib.request.urlopen", return_value=_make_mock_http_response(mock_llm_response)):
        plan = client.plan_eda_goal("design a sallen-key hpf with 10k resistors")

    assert plan["circuit_type"] == "sallen_key_hpf"
    assert plan["params"]["r1_kohm"] == 10
    assert plan["params"]["r2_kohm"] == 20
    assert plan["output_path"] == "outputs/local_hpf.asc"

    usage = client.last_usage
    assert usage["total_tokens"] == 390
    assert usage["estimated_cost_usd"] == 0.0


def test_local_mcp_agent_run_turn_orchestration(tmp_path):
    agent = LocalMCPAgent()
    out_asc = tmp_path / "test_rc_turn.asc"
    mock_client = MagicMock()
    mock_client.plan_eda_goal.return_value = {
        "circuit_type": "rc_filter",
        "params": {"r_kohm": 10, "c_nf": 100},
        "output_path": str(out_asc),
        "run_simulation": False,
    }
    mock_client.last_usage = {"total_tokens": 250, "estimated_cost_usd": 0.0}
    agent.orchestrator.client = mock_client

    history = []
    res = agent.run_turn("synthesize rc filter with 10k and 100nF", conversation_history=history)

    assert res["status"] in ("completed", "ok")
    assert out_asc.exists()
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[1]["role"] == "assistant"


def test_local_agent_ensure_server_running_env(monkeypatch):
    agent = LocalMCPAgent()
    monkeypatch.setenv("LLAMA_SERVER_PATH", "non_existent_server.exe")
    monkeypatch.setenv("LLAMA_MODEL_PATH", "non_existent_model.gguf")
    with patch.object(agent, "check_connection", side_effect=ConnectionError("Not running")):
        with pytest.raises(FileNotFoundError):
            agent.ensure_server_running()

