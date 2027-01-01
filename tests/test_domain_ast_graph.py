"""
Unit & Contract Tests for Multi-Domain App-AST State Graphs.
Evaluates graph reachability, Dijkstra/BFS transition pathfinding, and formal profile contracts
across all registered application domains (LTspice, Chrome, Word, Terminal).
"""

import pytest
from pathlib import Path
from tennenanchor.core.app_ast import ProfileRegistry, AppProfile, AppState, AppRecipe, AppPredicate, RecipeStep


@pytest.fixture
def registry():
    return ProfileRegistry()


class TestMultiDomainASTGraphs:
    """Evaluates multi-domain application AST profiles for structural correctness and pathfinding."""

    def test_registered_domains_exist(self, registry):
        """Ensures all standard desktop domains are discovered and loaded."""
        expected_domains = {"ltspice", "chrome", "winword", "terminal", "notepad"}
        loaded_domains = set(registry._cache.keys())
        for dom in expected_domains:
            assert dom in loaded_domains, f"Expected domain profile '{dom}' not loaded in registry!"

    def test_all_profiles_pass_graph_integrity(self, registry):
        """Verifies that all registered profiles have valid, well-formed state transition graphs."""
        for app_id, profile in registry._cache.items():
            report = profile.verify_graph_integrity()
            assert report["valid"], (
                f"Domain '{app_id}' failed graph integrity check!\n"
                f"Missing states: {report['missing_states']}\n"
                f"Missing recipes: {report['missing_recipes']}"
            )
            assert report["states_count"] > 0, f"Domain '{app_id}' has 0 states!"
            assert report["recipes_count"] > 0, f"Domain '{app_id}' has 0 recipes!"

    def test_ltspice_pathfinding(self, registry):
        """Tests BFS state-transition pathfinding in LTspice EDA domain."""
        profile = registry.get("ltspice")
        assert profile is not None

        # Path from empty workspace to waveform active
        path = profile.find_transition_path("empty_workspace", "waveform_active")
        assert path is not None
        assert path == ["open_schematic", "run_simulation"]

        # Path to self is empty list
        assert profile.find_transition_path("schematic_open", "schematic_open") == []

        # Non-existent state returns None
        assert profile.find_transition_path("empty_workspace", "non_existent_state") is None

    def test_terminal_pathfinding_and_cycles(self, registry):
        """Tests state-transition pathfinding and cycle recovery in Terminal domain."""
        profile = registry.get("terminal")
        assert profile is not None

        # From prompt ready to command running
        path1 = profile.find_transition_path("prompt_ready", "command_running")
        assert path1 == ["run_command"]

        # From command running back to prompt ready
        path2 = profile.find_transition_path("command_running", "prompt_ready")
        assert path2 == ["interrupt_command"]

    def test_notepad_recipes_and_pathfinding(self, registry):
        """Tests recipes and state graph structure in Notepad baseline domain."""
        profile = registry.get("notepad")
        assert profile is not None
        assert "editor_active" in profile.states
        assert "save_dialog" in profile.states
        assert "save_document" in profile.recipes
        assert "new_document" in profile.recipes

        # Path to self is empty list
        assert profile.find_transition_path("editor_active", "editor_active") == []

        # Recipes are callable from editor_active
        editor_state = profile.states["editor_active"]
        assert "save_document" in editor_state.available_recipes
        assert "new_document" in editor_state.available_recipes

    def test_synthetic_disconnected_graph_detection(self):
        """Tests that verify_graph_integrity accurately flags broken references and missing states."""
        bad_profile = AppProfile(
            app_id="broken_app",
            name="Broken App",
            states={
                "state_a": AppState(
                    state_id="state_a",
                    name="State A",
                    description="",
                    predicate=AppPredicate(min_controls=1),
                    available_recipes=["ghost_recipe"],  # Does not exist
                )
            },
            recipes={
                "recipe_1": AppRecipe(
                    recipe_id="recipe_1",
                    name="Recipe 1",
                    description="",
                    initial_state="state_a",
                    expected_final_state="missing_state_b",  # Does not exist
                )
            }
        )
        report = bad_profile.verify_graph_integrity()
        assert not report["valid"]
        assert any("missing_state_b" in s for s in report["missing_states"])
        assert any("ghost_recipe" in s for s in report["missing_recipes"])
