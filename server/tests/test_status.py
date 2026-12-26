"""claude-usage-status: one fix for each problem, no crash on any desktop or damaged cache."""
import importlib.util
import json
from pathlib import Path

import pytest

import usage_health
from test_usage_health import SIGNED_OUT, WORKING, failed, NOW

REPO = Path(__file__).resolve().parent.parent.parent
SPEC = importlib.util.spec_from_file_location('claude_usage_status', REPO/'scripts/claude-usage-status.py')
status = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(status)


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', 'KDE')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.setattr(status.time, 'time', lambda: NOW)
    calls = []

    def go(data, *arguments, running=True, display=None):
        monkeypatch.setattr(usage_health, 'load', lambda: data)
        monkeypatch.setattr(usage_health, 'display', lambda: display)
        monkeypatch.setattr(status, 'running', lambda: running)
        monkeypatch.setattr(status, 'browse', lambda url: calls.append(url) or True)
        monkeypatch.setattr(status, 'start', lambda unit: calls.append(unit) or True)
        code = status.main(list(arguments))
        return code, capsys.readouterr().out, calls
    return go


CASES = [(SIGNED_OUT, True, 'Sign in to Claude'), (failed('page_changed', 2), True, 'Update Claude Usage'),
         (failed('page_unreachable', 2), True, 'Check the internet connection'),
         ({**WORKING, '_checked': NOW-9999}, True, 'Open the browser'), ({}, True, 'Open the browser'),
         ({**failed('page_changed', 1), '_anthropic_status': {'indicator': 'major'}}, True, 'Claude is having problems'),
         (WORKING, False, 'Start Claude Usage')]


@pytest.mark.parametrize('data, running, title', CASES)
def test_names_exactly_one_fix_and_fails(run, data, running, title):
    code, out, _ = run(data, running=running)
    assert code == 1
    assert [words[1] for words in usage_health.WORDS.values() if words[1]+'\n' in out] == [title]


def test_working(run):
    code, out, _ = run(WORKING, display=('ok', 'Connected, 192.168.1.20'))
    assert code == 0 and '15%' in out and 'Connected, 192.168.1.20' in out and '--fix' not in out


def test_json(run):
    code, out, _ = run(SIGNED_OUT, '--json')
    assert code == 1 and json.loads(out)['code'] == 'signed_out'


def test_fix_only_starts_our_services_or_opens_a_page(run):
    assert run(WORKING, '--fix', running=False)[::2] == (0, [status.COLLECTOR])
    assert run(SIGNED_OUT, '--fix')[2][-1] == usage_health.USAGE_URL
    assert run(WORKING, '--fix', display=('bad', 'Sharing is not running'))[2][-1] == status.SHARING


def test_says_when_the_widget_is_not_on_the_panel(run, tmp_path):
    config = tmp_path/'plasma-org.kde.plasma.desktop-appletsrc'
    config.write_text('plugin=org.kde.plasma.digitalclock')
    assert 'not on your panel' in run(WORKING)[1]
    config.write_text('plugin=org.indri.claude-usage')
    assert 'not on your panel' not in run(WORKING)[1]


@pytest.mark.parametrize('desktop', ['KDE', 'GNOME', 'ubuntu:GNOME', 'XFCE', ''])
def test_no_desktop_tool_is_required(run, monkeypatch, desktop):
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', desktop)
    monkeypatch.setenv('PATH', '')
    assert run(WORKING)[0] == 0


def test_damaged_cache(run):
    code, out, _ = run({'_timestamp': 'x', '_scrape_fail_count': '5', 'meters': [{'label': 3, 'pct': 'high'}, 7]})
    assert code == 1 and 'Open the browser' in out
    assert run({**WORKING, 'meters': [{'label': None, 'pct': 'high'}, 7]})[0] == 0
