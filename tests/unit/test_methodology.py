from psyche.conversation.methodology import materially_changed, recommend_method


def test_auto_recommends_cbt_for_specific_thought_without_asserting_distortion():
    result = recommend_method("I made a mistake, so I keep thinking I'm incompetent at my whole job.")
    assert result.selected == "cbt"
    assert 0 <= result.confidence <= 1
    assert result.needs_clarification is False


def test_auto_recommends_schema_for_user_described_recurring_pattern():
    result = recommend_method("I often agree with friends and then feel resentful.")
    assert result.selected == "schema"
    assert "recurring" in result.rationale


def test_auto_uses_supportive_exploration_when_objective_is_unclear():
    result = recommend_method("It has been a difficult week.")
    assert result.selected == "supportive"
    assert result.needs_clarification is True


def test_topic_reevaluation_is_not_retriggered_by_paraphrased_same_work_topic():
    first = "I have been dreading the Monday team meeting."
    same_topic = "Mostly I worry my manager will criticize me in front of everyone."
    different_topic = "Separately, I want to discuss my dating relationship."
    assert materially_changed(first, same_topic) is False
    assert materially_changed(first, different_topic) is True
