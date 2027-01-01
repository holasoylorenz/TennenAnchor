"""Unit tests for Application State Tree (App-AST) engine and ProfileRegistry."""

import json
from pathlib import Path
import pytest
from tennenanchor.core.app_ast import AppPredicate, AppProfile, AppRecipe, AppState, ProfileRegistry, RecipeStep


def test_app_predicate_evaluation():
    """Verifies predicate evaluation over title and control sets."""
    pred = AppPredicate(
        title_contains="LTspice",
        has_controls=["Run/Pause", "Wire"],
        min_controls=2,
    )

    # Positive match
    elements = [
        {"id": 1, "name": "Run/Pause", "type": "Btn"},
        {"id": 2, "name": "Wire", "type": "Btn"},
        {"id": 3, "name": "Resistor", "type": "Btn"},
    ]
    assert pred.evaluate("LTspice - [circuit.asc]", elements) is True

    # Title mismatch
    assert pred.evaluate("Calculator", elements) is False

    # Missing required control
    elements_missing = [{"id": 1, "name": "Run/Pause", "type": "Btn"}]
    assert pred.evaluate("LTspice - [circuit.asc]", elements_missing) is False


def test_app_profile_serialization_roundtrip(tmp_path: Path):
    """Verifies that an AppProfile serializes to JSON and deserializes identically."""
    pred = AppPredicate(title_contains="LTspice", has_controls=["Open"])
    state = AppState(
        state_id="idle",
        name="Idle Workspace",
        description="Empty workspace",
        predicate=pred,
        available_recipes=["open_file"],
    )
    step = RecipeStep(action="hotkey", keys=["ctrl", "o"], wait_ms=300)
    recipe = AppRecipe(
        recipe_id="open_file",
        name="Open File",
        description="Opens a file",
        parameters=["path"],
        steps=[step],
    )
    profile = AppProfile(
        app_id="testapp",
        name="Test Application",
        executable_patterns=["test.exe"],
        states={"idle": state},
        recipes={"open_file": recipe},
        domain_hints={"version": 1},
    )

    data = profile.to_dict()
    assert data["app_id"] == "testapp"
    assert "idle" in data["states"]
    assert "open_file" in data["recipes"]

    # Reconstitute
    reconstituted = AppProfile.from_dict(data)
    assert reconstituted.app_id == "testapp"
    assert reconstituted.states["idle"].name == "Idle Workspace"
    assert reconstituted.recipes["open_file"].steps[0].keys == ["ctrl", "o"]


def test_profile_registry_discovery():
    """Verifies that ProfileRegistry discovers pre-seeded apps like ltspice and winword."""
    registry = ProfileRegistry()
    apps = registry.list_apps()
    assert "ltspice" in apps
    assert "winword" in apps

    ltspice = registry.get("ltspice")
    assert ltspice is not None
    assert "empty_workspace" in ltspice.states
    assert "open_schematic" in ltspice.recipes


def test_recipe_parameter_normalization_and_equality():
    """Verifies that AppRecipe normalizes strings and dicts into RecipeParameter objects with equality."""
    # From string list
    recipe_str = AppRecipe.from_dict({
        "recipe_id": "r_str",
        "name": "R Str",
        "parameters": ["file_path", "delay"],
        "steps": []
    })
    assert recipe_str.parameter_names == ["file_path", "delay"]
    assert "file_path" in recipe_str.parameters
    assert recipe_str.parameters[0] == "file_path"
    assert str(recipe_str.parameters[0]) == "file_path"

    # From dict list (rich schema)
    recipe_dict = AppRecipe.from_dict({
        "recipe_id": "r_dict",
        "name": "R Dict",
        "parameters": [
            {"name": "url", "type": "string", "required": True, "description": "Target URL"},
            {"name": "timeout", "type": "number", "required": False}
        ],
        "steps": []
    })
    assert recipe_dict.parameter_names == ["url", "timeout"]
    assert recipe_dict.parameters[0].name == "url"
    assert recipe_dict.parameters[0].description == "Target URL"
    assert recipe_dict.parameters[1].required is False
    assert "url" in recipe_dict.parameters
    assert recipe_dict.parameters[0] == "url"


def test_modal_barrier_states_in_integrity_check():
    """Verifies that modal barrier states (is_modal=True) are excluded from dead-end/orphan warnings."""
    pred = AppPredicate(min_controls=1)
    profile = AppProfile(
        app_id="modal_app",
        name="Modal App",
        states={
            "main": AppState("main", "Main", "", pred, available_recipes=["open_prompt"]),
            "prompt_dialog": AppState("prompt_dialog", "Prompt Dialog", "", pred, available_recipes=[], is_modal=True),
        },
        recipes={
            "open_prompt": AppRecipe("open_prompt", "Open Prompt", "", parameters=[], initial_state="main", expected_final_state="prompt_dialog"),
        }
    )
    report = profile.verify_graph_integrity()
    assert report["valid"] is True
    # Even though prompt_dialog has 0 available recipes and 0 out-degree, it is tagged modal and thus not a dead end
    assert "prompt_dialog" not in report["dead_ends"]
    assert len(report["orphan_states"]) == 0


def test_step_parameter_linting_in_integrity_check():
    """Verifies that verify_graph_integrity catches step template variables missing from recipe declarations."""
    pred = AppPredicate(min_controls=1)
    profile = AppProfile(
        app_id="lint_app",
        name="Lint App",
        states={
            "s1": AppState("s1", "S1", "", pred, available_recipes=["test_recipe"]),
        },
        recipes={
            "test_recipe": AppRecipe(
                "test_recipe",
                "Test Recipe",
                "",
                parameters=["declared_param"],
                steps=[
                    RecipeStep(action="type", text="Hello {declared_param}!"),
                    RecipeStep(action="type", text="Unreferenced {secret_token}!"),
                ]
            )
        }
    )
    report = profile.verify_graph_integrity()
    assert report["valid"] is False
    assert len(report["undeclared_parameters"]) == 1
    assert "secret_token" in report["undeclared_parameters"][0]

