import json

from bob_client import build_prompt


def turn(q, r=None):
    return dict(question=q, reply=r) if r is not None else dict(question=q)


def test_single_turn_is_just_the_question():
    assert build_prompt([turn('Hi')]) == 'Hi'


def test_history_format_is_unchanged_when_it_fits():
    turns = [turn('First question', 'First answer'), turn('Zürich?', 'ja'), turn('Follow-up')]
    history = [dict(question='First question', reply='First answer'), dict(question='Zürich?', reply='ja')]
    assert build_prompt(turns) == ('Previous conversation (JSON):\n' + json.dumps(history, ensure_ascii=False)
                                   + '\n\nCurrent question:\nFollow-up')


def test_errored_turns_stay_in_history_with_null_reply():
    prompt = build_prompt([turn('Q1'), turn('Q2')])
    assert '"reply": null' in prompt


def test_budget_drops_oldest_turns_first_and_says_so():
    turns = [turn(f'question {i}', 'x' * 100) for i in range(10)] + [turn('now')]
    prompt = build_prompt(turns, max_chars=400)
    assert prompt.endswith('Current question:\nnow')
    assert 'question 9' in prompt and 'question 0' not in prompt
    omitted = int(prompt.split('the ')[1].split(' ')[0])
    assert 0 < omitted < 10 and f'{omitted} oldest turns omitted for length' in prompt
    history = json.loads(prompt.split(':\n')[1].split('\n\nCurrent')[0])
    assert len(history) == 10 - omitted
    assert len(json.dumps(history)) <= 400


def test_singular_wording_for_one_omitted_turn():
    turns = [turn('old', 'x' * 500), turn('new', 'y'), turn('now')]
    assert 'the 1 oldest turn omitted for length' in build_prompt(turns, max_chars=200)


def test_nothing_fits_keeps_current_question_and_empty_history():
    prompt = build_prompt([turn('big', 'x' * 1000), turn('now')], max_chars=50)
    assert 'the 1 oldest turn omitted' in prompt and '\n[]\n' in prompt and prompt.endswith('now')


def test_the_current_question_is_never_truncated():
    long = 'q' * 100_000
    assert build_prompt([turn('a', 'b'), turn(long)], max_chars=100).endswith(long)
