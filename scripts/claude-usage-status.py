#!/usr/bin/env python3
"""Show where Claude usage readings stop, and fix it.

A reading travels Claude -> usage page -> Claude Usage -> Homeboard TV. This
names the first broken link and the one thing to do about it.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent/'server',
               Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'claude-usage',
               Path('/usr/share/claude-usage')):
    if (folder/'usage_health.py').exists():
        sys.path.insert(0, str(folder))
        break
import usage_health

COLLECTOR = 'claude-usage-fetch.service'
SHARING = 'claude-usage-homeboard.service'
LAUNCHD = 'studio.indri.claude-usage'
GNOME_EXTENSION = 'claude-usage@indri.studio'
KDE_WIDGET = 'org.indri.claude-usage'
COLORS = {'ok': '121;228;191', 'bad': '255;220;128', 'un': '150;160;170'}
MARKS = {'ok': '✓', 'bad': '!', 'un': '–'}


def quiet(*command):
    """(worked, output), also when the program is not installed."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False, ''
    return done.returncode == 0, done.stdout


def running():
    if sys.platform == 'darwin':
        return quiet('launchctl', 'print', f'gui/{os.getuid()}/{LAUNCHD}')[0]
    return quiet('systemctl', '--user', 'is-active', COLLECTOR)[0]


def check():
    data = usage_health.load()
    return data, usage_health.verdict(data, time.time(), running(), usage_health.display())


def widget_hint():
    """Installed is not the same as visible: on 2026-12-26 the widget had never been on the panel."""
    desktop = (os.environ.get('XDG_CURRENT_DESKTOP') or '').upper()
    if 'KDE' in desktop:
        config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home()/'.config')/'plasma-org.kde.plasma.desktop-appletsrc'
        try:
            if KDE_WIDGET not in config.read_text(errors='replace'):
                return 'The widget is not on your panel. Right-click the panel, choose Add Widgets and search for Claude Usage.'
        except OSError:
            pass
    elif 'GNOME' in desktop:
        found, text = quiet('gnome-extensions', 'info', GNOME_EXTENSION)
        if not found:
            return 'The panel indicator is not installed. Run the installer again, then log out and in.'
        if 'ENABLED' not in text and 'ACTIVE' not in text:
            return f'The panel indicator is off. Run: gnome-extensions enable {GNOME_EXTENSION}'
    return None


def orphan_hint():
    """Chrome keeps an extension loaded from a folder that is gone, without checking anything."""
    for prefs in (Path.home()/'.config/google-chrome/Default/Preferences',
                  Path.home()/'Library/Application Support/Google/Chrome/Default/Preferences'):
        try:
            for extension in json.loads(prefs.read_text())['extensions']['settings'].values():
                path = extension.get('path') or ''
                if 'claude-usage' in path and Path(path).is_absolute() and not Path(path).exists():
                    return f'Chrome still points to a removed copy at {path}. Remove it at chrome://extensions and load the new one.'
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            pass
    return None


def hints(data, health):
    if data.get('_ext_version_mismatch'):
        yield 'The browser runs an older extension. Open chrome://extensions and reload Claude Usage Tracker.'
    if health['code'] == 'page_changed' and data.get('_parse_failure') == 'locale_or_layout':
        yield 'If Claude is not in English in this browser, change its language to English.'
    for hint in (widget_hint(), orphan_hint()):
        if hint:
            yield hint


def working(health):
    return not health['code'] and all(link['state'] == 'ok' for link in health['links'])


def show(data, health, color):
    paint = (lambda text, state: f'\033[38;2;{COLORS[state]}m{text}\033[0m') if color else (lambda text, state: text)
    bold = (lambda text: f'\033[1m{text}\033[0m') if color else str
    print()
    for link in health['links']:
        print(' ' + paint(f"{MARKS[link['state']]} {link['name']:<14}", link['state']) + link['text'])
    print()
    if health['code']:
        print(bold(health['title']) + '\n' + health['detail'])
        if health['button']:
            print(f"  claude-usage-status --fix   {health['button']}")
        if health['reading']:
            count = health['failures']
            print(paint(f"\nLast reading {usage_health.when(health['reading'])}."
                        + (f" {count} check{'s have' if count > 1 else ' has'} failed." if count else ''), 'un'))
    else:
        meters = data.get('meters')
        for meter in meters if isinstance(meters, list) else []:
            percent = usage_health.number(meter.get('pct')) if isinstance(meter, dict) else None
            if not isinstance(meter, dict):
                continue
            percent = int(min(100, percent or 0))
            filled = round(percent/10)
            print(f" {str(meter.get('label') or '?')[:30]:<30} {percent:3d}%  " + paint('█'*filled, 'ok') + paint('░'*(10-filled), 'un'))
        display = next((link for link in health['links'] if link['name'] == 'Homeboard TV'), None)
        if display and display['state'] == 'bad':
            print('\n' + bold('Homeboard TV is not receiving readings') + '\n  claude-usage-status --fix   Start sharing again')
    for hint in hints(data, health):
        print('\n' + hint)
    print()


def browse(url):
    """Open a page outside our own service, so that restarting it never closes the browser."""
    if sys.platform == 'darwin':
        return quiet('open', url)[0]
    if shutil.which('systemd-run') and quiet('systemd-run', '--user', '--quiet', '--collect',
                                             '--property=ExitType=cgroup', 'xdg-open', url)[0]:
        return True
    return quiet('xdg-open', url)[0]


def start(unit):
    if sys.platform == 'darwin':
        return quiet('launchctl', 'kickstart', '-k', f'gui/{os.getuid()}/{LAUNCHD}')[0]
    quiet('systemctl', '--user', 'reset-failed', unit)
    return quiet('systemctl', '--user', 'restart', unit)[0]


def fix(health):
    """Start our own services or open one page. Never signs in, forgets a TV or changes the browser."""
    done = True
    if not running():
        done = start(COLLECTOR)
        print('Claude Usage started.' if done else f'Claude Usage did not start. See: journalctl --user -u {COLLECTOR}')
    if health['url']:
        opened = browse(health['url'])
        print(f"{health['detail']}\nOpened {health['url']}" if opened else f"Open {health['url']}")
        return done and opened
    display = usage_health.display()
    if display and display[0] == 'bad':
        started = start(SHARING)
        print('Sharing with the TV started.' if started else
              'Connect the TV again: open Claude Usage — Connect Homeboard from the applications menu.')
        return done and started
    if done and not health['code']:
        print('Nothing to fix.')
    return done


def main(arguments=None):
    parser = argparse.ArgumentParser(prog='claude-usage-status', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog='Exits 0 only when everything works.')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--json', action='store_true', help='print the verdict for a script')
    group.add_argument('--fix', action='store_true', help='start our own services or open the page that fixes it')
    options = parser.parse_args(arguments)
    data, health = check()
    if options.fix:
        return 0 if fix(health) else 1
    if options.json:
        print(json.dumps(health, indent=2))
    else:
        show(data, health, sys.stdout.isatty() and not os.environ.get('NO_COLOR'))
    return 0 if working(health) else 1


if __name__ == '__main__':
    sys.exit(main())
