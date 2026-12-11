from src.screening_pipeline.speech_filter import is_stt_prompt_echo

QUESTION = "What is the difference between a left join and an inner join?"


def test_old_key_terms_hint_is_an_echo():
    assert is_stt_prompt_echo("Key terms, 404, Not Found.", None)
    assert is_stt_prompt_echo("Key term, def.", QUESTION)


def test_copy_of_the_question_is_an_echo():
    assert is_stt_prompt_echo("What is the difference between a left join", QUESTION)
    assert is_stt_prompt_echo("left join and an inner join?", QUESTION)


def test_real_answers_are_kept():
    # Short overlaps with the question can be genuine answers.
    assert not is_stt_prompt_echo("Inner join.", QUESTION)
    assert not is_stt_prompt_echo("A left join keeps all rows of the left table.", QUESTION)
    assert not is_stt_prompt_echo("The key is the primary key.", QUESTION)
    assert not is_stt_prompt_echo("left join and an inner join?", None)
    assert not is_stt_prompt_echo("", QUESTION)
