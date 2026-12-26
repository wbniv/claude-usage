"""Say what is wrong with the usage readings, since when, and the one thing that fixes it.

Every surface uses this verdict: the desktop panels read it from health.json,
which the local server writes, and claude-usage-status, the macOS menu bar and
the Homeboard sender import it. Nobody else decides what broke.

A reading travels Claude -> usage page -> Claude Usage -> Homeboard TV. The
verdict names the first broken link, because everything after it fails too.
"""
import json
import os
import time
from pathlib import Path

USAGE_URL = 'https://claude.ai/settings/usage'
STATUS_URL = 'https://status.claude.com'
UPDATE_URL = 'https://github.com/wbniv/claude-usage#readme'

# The extension checks every 7 min. Two missed checks and some jitter.
SILENT = 15*60
# A reading older than this is not shown as current anywhere.
OLD = 20*60
# What the extension may report. It sends the code only, never an address or page text.
REPORTED = ('signed_out', 'page_changed', 'page_unreachable')

_STATE = Path(os.environ.get('XDG_STATE_HOME') or Path.home()/'.local/state')
PAIRING = Path.home()/'.local/state/homeboard-tv/claude-display.json'
SENDER = Path(os.environ.get('XDG_RUNTIME_DIR') or _STATE)/'claude-usage-homeboard.json'
CACHE = Path(os.environ.get('XDG_CACHE_HOME') or Path.home()/'.cache')/'claude-usage'/'usage.json'

# code: (panel, title, notification title, detail, button, address the button opens)
WORDS = {
    'signed_out': ('Sign in', 'Sign in to Claude', 'Claude Usage is signed out',
                   'The browser was signed out {since}. Sign in once and the readings come back by themselves.',
                   'Sign in', USAGE_URL),
    'claude_down': ('Claude is down', 'Claude is having problems', 'Claude is having problems',
                    'Nothing to do. The readings come back by themselves.', 'Status page', STATUS_URL),
    'page_changed': ('Update', 'Update Claude Usage', 'Claude Usage cannot read the usage page',
                     'The page opens, but no numbers were found since {since}. Install the newest Claude Usage.',
                     'How to update', UPDATE_URL),
    'page_unreachable': ('Check internet', 'Check the internet connection', 'The usage page does not open',
                         'The browser could not load the usage page since {since}.', 'Try the page', USAGE_URL),
    'browser_closed': ('Open browser', 'Open the browser', 'The browser has stopped checking',
                       'No check since {since}. Open the browser that has the Claude Usage extension.',
                       'Open browser', USAGE_URL),
    'collector_down': ('Start', 'Start Claude Usage', 'Claude Usage is not running',
                       'Its background service has stopped.', 'Start', ''),
}


def number(value):
    """The cache can be edited by hand or written by an older version. Take only real numbers."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def when(at, now=None):
    if not at:
        return 'an unknown time'
    now = now or time.time()
    then, today = time.localtime(at), time.localtime(now)
    if then[:3] == today[:3]:
        return time.strftime('%H:%M', then)
    return time.strftime('%a %H:%M' if 0 <= now-at < 6*86400 else '%Y-%m-%d %H:%M', then)


def ago(at, now):
    minutes = max(0, int((now-at)/60))
    return 'less than a minute ago' if minutes < 1 else f'{minutes} min ago' if minutes < 120 else 'at ' + when(at, now)


def outage(data):
    status = data.get('_anthropic_status')
    if not isinstance(status, dict):
        return False
    return ((status.get('indicator') or 'none') != 'none' or
            (status.get('claude_ai_component_status') or 'operational') != 'operational')


def problem(data, now, running=True):
    """(code, since) of the first broken link, or (None, None)."""
    reading = number(data.get('_timestamp'))
    checked = number(data.get('_checked')) or reading
    failures = int(number(data.get('_scrape_fail_count')) or 0)
    reported = data.get('_problem') if data.get('_problem') in REPORTED else None
    since = number(data.get('_problem_since')) or reading
    if failures and reported == 'signed_out':
        return 'signed_out', since
    if not running:
        return 'collector_down', checked
    if not checked or now-checked > SILENT:
        return 'browser_closed', checked
    if failures and outage(data):
        return 'claude_down', since
    if failures >= 2 or not reading or now-reading > OLD:
        # An extension too old to say why is itself a reason to update.
        return reported or 'page_changed', since
    return None, None


def verdict(data, now=None, running=True, tv=None):
    now = now or time.time()
    data = data if isinstance(data, dict) else {}
    code, since = problem(data, now, running)
    reading = number(data.get('_timestamp'))
    checked = number(data.get('_checked')) or reading
    panel, title, notice, detail, button, url = WORDS.get(code, ('',)*6)
    since_text = when(since, now) if since else ''
    if code and not since:
        detail = 'No browser has sent a reading yet. Open the one that has the Claude Usage extension.'
    links = [
        ('Claude', 'bad' if code in ('signed_out', 'claude_down') else 'ok' if code in (None, 'page_changed') else 'un',
         f'Signed out since {since_text}' if code == 'signed_out' else 'Reports problems' if code == 'claude_down'
         else 'Signed in' if code in (None, 'page_changed') else 'Unknown'),
        ('Usage page', 'ok' if code is None else 'bad' if code in ('page_changed', 'page_unreachable') else 'un',
         f'Read {ago(reading, now)}' if code is None else 'No numbers found' if code == 'page_changed'
         else 'Does not open' if code == 'page_unreachable' else 'Nothing to read'),
        ('Claude Usage', 'bad' if not running or code == 'browser_closed' else 'ok',
         'Not running' if not running else ('No check since ' + when(since, now) if since else 'No check yet')
         if code == 'browser_closed' else 'Working'),
    ]
    if tv:
        links.append(('Homeboard TV',) + tv)
    return dict(at=int(now), code=code, since=int(since) if since else None, reading=int(reading) if reading else None,
                checked=int(checked) if checked else None, failures=int(number(data.get('_scrape_fail_count')) or 0),
                panel=panel, title=title, notice=notice, detail=detail.format(since=since_text), button=button, url=url,
                calm=code == 'claude_down', links=[dict(name=n, state=s, text=t) for n, s, t in links])


def alive(pid):
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError, TypeError):
        return False
    return True


def display(pairing=PAIRING, sender=SENDER):
    """(state, text) of the paired Homeboard, or None when no TV was ever connected."""
    if not pairing.exists():
        return None
    try:
        state = json.loads(sender.read_text())
        # A refusal ends the sender, and is still the reason nothing arrives.
        if state['state'] == 'refused' or alive(state['pid']):
            return ({'connected': 'ok', 'refused': 'bad'}.get(state['state'], 'un'), str(state['text']))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 'bad', 'Sharing is not running'


def load(cache=CACHE):
    try:
        data = json.loads(Path(cache).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
