import json

import usage_health
import usage_notify
from test_usage_health import NOW, SIGNED_OUT, WORKING, failed


class Desktop:
    def __init__(self, ready=True):
        self.log, self.ready = [], ready

    def show(self, health):
        self.log.append(health['code'])
        return self.ready

    def hide(self):
        self.log.append('hide')


def notifier():
    desktop = Desktop()
    return desktop.log, usage_notify.Notifier(desktop)


def test_one_message_for_each_problem_and_it_clears_itself():
    log, one = notifier()
    for step in range(3):
        one.update(usage_health.verdict({**SIGNED_OUT, '_scrape_fail_count': step+1}, NOW), NOW+step*30)
    assert log == ['signed_out']
    one.update(usage_health.verdict(WORKING, NOW), NOW+90)
    assert log == ['signed_out', 'hide']
    one.update(usage_health.verdict(failed('page_changed', 2), NOW), NOW+120)
    assert log[-1] == 'page_changed'


def test_tries_again_until_the_desktop_is_ready_after_login():
    desktop = Desktop(ready=False)
    one = usage_notify.Notifier(desktop)
    signed_out = usage_health.verdict(SIGNED_OUT, NOW)
    one.update(signed_out, NOW)
    desktop.ready = True
    one.update(signed_out, NOW+30)
    one.update(signed_out, NOW+60)
    assert desktop.log == ['signed_out', 'signed_out']


def test_closed_browser_waits_after_login_and_resume():
    closed = usage_health.verdict({**WORKING, '_checked': NOW-9999, '_timestamp': NOW-9999}, NOW)
    assert closed['code'] == 'browser_closed'
    log, one = notifier()
    for second in range(0, 900, 30):
        one.update(closed, NOW+second)
    assert log == []
    one.update(closed, NOW+5000)      # the computer slept
    assert log == []
    for second in range(5000, 5901, 30):
        one.update(closed, NOW+second)
    assert log == ['browser_closed']


def test_never_installed_browser_extension_is_not_announced():
    log, one = notifier()
    for second in range(0, 2000, 30):
        one.update(usage_health.verdict({}, NOW), NOW+second)
    assert log == []


def test_reporter_writes_the_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(usage_health, 'display', lambda: None)
    cache = tmp_path/'usage.json'
    cache.write_text(json.dumps(SIGNED_OUT))
    log, one = notifier()
    usage_notify.Reporter(cache, one).tick(NOW)
    saved = json.loads((tmp_path/'health.json').read_text())
    assert saved['code'] == 'signed_out' and saved['at'] == NOW
    assert (tmp_path/'health.json').stat().st_mode & 0o777 == 0o600
    assert log == ['signed_out']
