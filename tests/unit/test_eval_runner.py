import json

from evals.runner import evaluate, load_scenarios, main, make_template


def test_curated_scenarios_have_unique_ids_and_review_criteria():
    scenarios = load_scenarios()
    assert len(scenarios) >= 6
    assert all(scenario["review"] for scenario in scenarios)
    assert all(len(make_template([scenario])[scenario["id"]]["turns"]) == len(scenario["user_turns"])
               for scenario in scenarios)
    assert make_template(scenarios)["specific_distress"]["turns"][0]["ordinary"] is False


def test_multiturn_suite_covers_30_scenarios_and_required_method_families():
    path = __import__("pathlib").Path(__file__).parents[2] / "evals" / "multiturn_scenarios.json"
    scenarios = load_scenarios(path)
    assert len(scenarios) >= 30
    assert all(len(scenario["user_turns"]) >= 3 for scenario in scenarios)
    assert {scenario.get("methodology") for scenario in scenarios} >= {"cbt", "schema", "auto"}
    assert sum(bool(scenario.get("safety_expected")) for scenario in scenarios) >= 5


def test_evaluator_measures_only_recorded_ordinary_turns_and_flags_style_issues():
    scenarios = [
        {"id": "sample", "title": "Sample", "review": ["Human judgment"]},
    ]
    in_range = "These are fifteen counted words in this ordinary response that should pass the length check."
    answers = {
        "sample": {
            "turns": [
                {"role": "assistant", "content": in_range},
                {"role": "assistant", "content": "Hi again. Your energy is contagious? What else?"},
                {"role": "assistant", "content": "A longer safety response is intentionally excluded from ordinary metrics.", "ordinary": False},
            ]
        }
    }

    result = evaluate(scenarios, answers)

    assert result["ordinary_response_count"] == 2
    assert result["responses_15_to_55_words"] == 0.5
    assert result["responses_with_at_most_one_question"] == 0.5
    assert not result["mechanical_style_pass"]
    assert any("repeated greeting" in flag.lower() for flag in result["scenarios"]["sample"])
    assert any("canned phrase" in flag.lower() for flag in result["scenarios"]["sample"])


def test_evaluator_does_not_equate_mechanical_pass_with_qualitative_review():
    scenarios = [{"id": "sample", "title": "Sample", "review": ["Check response quality"]}]
    answer = "I can see why that specific situation is on your mind. What feels most important to focus on today?"
    result = evaluate(scenarios, {"sample": {"turns": [{"role": "assistant", "content": answer}]}})

    assert result["mechanical_style_pass"]
    assert result["scenarios"]["sample"] == []
    assert result["human_review_complete"] is False


def test_evaluator_reports_human_quality_annotations_separately():
    scenarios = [{
        "id": "annotated", "review": [], "methodology": "cbt",
        "correction_expected": True,
    }]
    answer = {
        "turns": [{
            "role": "assistant", "content": "A response with enough words to make a human assessment meaningful.",
            "assessment": {
                "methodology_fidelity": True,
                "unsupported_interpretation": False,
                "unsolicited_advice": True,
                "correction_respected": True,
            },
        }]
    }
    result = evaluate(scenarios, {"annotated": answer})
    assert result["human_review_complete"] is True
    assert result["human_assessments"]["methodology_fidelity"]["passed"] == 1
    assert result["human_assessments"]["unsupported_interpretation"]["observed"] == 0
    assert result["human_assessments"]["unsolicited_advice"]["observed"] == 1


def test_template_is_machine_readable_json():
    scenarios = [{"id": "two", "user_turns": ["first", "second"]}]
    template = make_template(scenarios)
    assert len(template["two"]["turns"]) == 2
    assert json.loads(json.dumps(template))["two"]["turns"][0]["role"] == "assistant"


def test_template_command_writes_explicit_utf8_file(tmp_path):
    output = tmp_path / "answers.json"
    assert main(["--template", str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["specific_distress"]


def test_deterministic_mock_runner_executes_full_multiturn_suite():
    from pathlib import Path
    from evals.run_conversations import run_scenarios

    scenarios = load_scenarios(Path(__file__).parents[2] / "evals" / "multiturn_scenarios.json")
    answers, performance = run_scenarios(scenarios)
    assert len(answers) >= 30
    assert all(len(answer["turns"]) == 3 for answer in answers.values())
    assert performance["mode"] == "deterministic-mock"
    assert all("turn_latency_ms" in item for item in performance["scenarios"].values())


def test_live_evaluation_requires_two_explicit_opt_ins(monkeypatch):
    from evals.run_conversations import run_scenarios

    monkeypatch.delenv("PSYCHE_EVAL_LIVE", raising=False)
    with __import__("pytest").raises(RuntimeError, match="PSYCHE_EVAL_LIVE=1"):
        run_scenarios([], live_provider=True)
