"""One fixture for each verdict. SIGNED_OUT is what the cache held on 2026-12-24, when nobody was told for 36 hours."""
import json
import os

import pytest

import usage_health as health

NOW = 1_798_200_000
SIGNED_OUT = {'_timestamp': NOW-36*3600, '_checked': NOW-60, '_scrape_fail_count': 313, '_problem': 'signed_out',
              '_problem_since': NOW-36*3600+720, 'meters': [{'label': 'All models', 'pct': 15}]}
WORKING = {'_timestamp': NOW-60, '_checked': NOW-60, '_scrape_fail_count': 0, 'meters': [{'label': 'All models', 'pct': 15}]}
DOWN = {'_anthropic_status': {'indicator': 'major'}}


def failed(problem, count):
    return {**WORKING, '_problem': problem, '_problem_since': NOW-420, '_scrape_fail_count': count}


@pytest.mark.parametrize('data, running, code', [
    (WORKING, True, None),
    (SIGNED_OUT, True, 'signed_out'),
    (failed('signed_out', 1), True, 'signed_out'),
    (failed('page_changed', 1), True, None),
    (failed('page_changed', 2), True, 'page_changed'),
    (failed('page_unreachable', 1), True, None),
    (failed('page_unreachable', 2), True, 'page_unreachable'),
    ({**failed(None, 2)}, True, 'page_changed'),
    ({**failed('page_changed', 1), **DOWN}, True, 'claude_down'),
    ({**WORKING, **DOWN}, True, None),
    ({**WORKING, '_timestamp': NOW-960, '_checked': NOW-960}, True, 'browser_closed'),
    ({**WORKING, '_timestamp': NOW-960}, True, None),
    (WORKING, False, 'collector_down'),
    ({}, True, 'browser_closed'),
    # Two problems: the earlier link wins, because fixing the later one changes nothing.
    (SIGNED_OUT, False, 'signed_out'),
    ({**SIGNED_OUT, '_checked': NOW-7200}, True, 'signed_out'),
    ({**SIGNED_OUT, **DOWN}, True, 'signed_out'),
    # Hand-edited or older cache.
    ({'_timestamp': 'x', '_checked': True, '_scrape_fail_count': '5', '_problem': 'evil', '_anthropic_status': 'x'}, True, 'browser_closed'),
])
def test_first_broken_link(data, running, code):
    result = health.verdict(data, NOW, running)
    assert result['code'] == code
    broken = [link['name'] for link in result['links'] if link['state'] == 'bad']
    assert bool(broken) == bool(code)
    assert bool(result['title']) == bool(result['panel']) == bool(code)
    assert '{' not in result['detail']


def test_signed_out_says_when_and_what_to_do():
    result = health.verdict(SIGNED_OUT, NOW)
    assert result['title'] == 'Sign in to Claude' and result['url'] == health.USAGE_URL
    assert health.when(SIGNED_OUT['_problem_since'], NOW) in result['detail']
    assert result['failures'] == 313 and result['reading'] == SIGNED_OUT['_timestamp']


def test_when_names_the_day_only_if_needed():
    assert len(health.when(NOW-60, NOW)) == 5
    assert health.when(NOW-2*86400, NOW)[3] == ' '
    assert health.when(NOW-30*86400, NOW)[4] == '-'


def test_display(tmp_path):
    pairing, sender = tmp_path/'pairing', tmp_path/'sender'
    assert health.display(pairing, sender) is None
    pairing.write_text('{}')
    assert health.display(pairing, sender) == ('bad', 'Sharing is not running')
    sender.write_text(json.dumps(dict(pid=os.getpid(), state='connected', text='Connected, 192.168.1.20')))
    assert health.display(pairing, sender) == ('ok', 'Connected, 192.168.1.20')
    sender.write_text(json.dumps(dict(pid=2**22+1, state='connected', text='x')))
    assert health.display(pairing, sender)[0] == 'bad'
    sender.write_text(json.dumps(dict(pid=2**22+1, state='refused', text='The TV has stopped sharing')))
    assert health.display(pairing, sender) == ('bad', 'The TV has stopped sharing')
