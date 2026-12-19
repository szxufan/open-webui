"""What ask_user accepts from a model before its question reaches the user."""

import json

import pytest

from open_webui.tools.builtin import ask_user
from open_webui.utils.ask_user import normalize_ask_user_request
from open_webui.utils.tools import get_builtin_tool_spec

OPTIONS = [
    {'label': 'Formal', 'description': 'Best for official documents'},
    {'label': 'Casual', 'description': 'Best for chatting with friends'},
]

# A real call: the model followed a generic ask-the-user shape and left out the id.
UNLABELED_QUESTION = {
    'header': '公子贵姓？',
    'question': '小女子尚未得知公子称谓，斗胆请问，该如何称呼公子？',
    'options': [
        {'label': '称我公子', 'description': "暂以'公子'相称"},
        {'label': '称我姑娘', 'description': "暂以'姑娘'相称"},
    ],
    'allow_other': False,
}


def labeled(question_id):
    return {'id': question_id, 'question': 'Which tone should the reply use?', 'options': OPTIONS}


def test_a_question_without_an_id_is_numbered_by_its_position():
    prompt = normalize_ask_user_request({'questions': [UNLABELED_QUESTION]})

    question = prompt['questions'][0]
    assert question['id'] == 'question_1'
    assert question['header'] == '公子贵姓？'
    assert question['allow_other'] is False


def test_a_generated_id_never_takes_one_the_model_already_used():
    prompt = normalize_ask_user_request({'questions': [labeled(''), labeled('question_1'), labeled('  ')]})

    assert [question['id'] for question in prompt['questions']] == ['question_2', 'question_1', 'question_3']


def test_ids_the_model_supplied_are_kept_and_still_have_to_differ():
    prompt = normalize_ask_user_request({'questions': [labeled('tone'), labeled('length')]})

    assert [question['id'] for question in prompt['questions']] == ['tone', 'length']
    with pytest.raises(ValueError, match='Duplicate question id: tone'):
        normalize_ask_user_request({'questions': [labeled('tone'), labeled(' tone ')]})


def test_the_schema_tells_the_model_what_the_tool_accepts():
    parameters = get_builtin_tool_spec(ask_user)['parameters']
    question = parameters['properties']['questions']['items']
    option = question['properties']['options']

    assert question['required'] == ['question', 'options']
    assert question['properties']['id']['type'] == 'string'
    assert option['minItems'] == 2
    assert option['maxItems'] == 3
    assert option['items']['required'] == ['label', 'description']


@pytest.mark.asyncio
async def test_ask_user_shows_a_question_that_arrived_without_an_id():
    shown = []

    async def event_call(event):
        shown.append(event)
        return {'status': 'answered', 'answers': {'question_1': '称我公子'}}

    result = json.loads(await ask_user(questions=[UNLABELED_QUESTION], __event_call__=event_call))

    assert result == {'status': 'answered', 'answers': {'question_1': '称我公子'}}
    assert shown[0]['type'] == 'request:user_input'
    assert [question['id'] for question in shown[0]['data']['questions']] == ['question_1']
