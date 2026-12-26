"""One desktop notification for each problem, from the background service, so it needs no panel widget (Linux)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import usage_health

# How long the service must have been awake before "the browser is closed" is worth
# saying: right after login or resume the browser has not had a chance to check.
SETTLE = usage_health.SILENT
NAME, PATH = 'org.freedesktop.Notifications', '/org/freedesktop/Notifications'


def fix_command():
    for path in (Path.home()/'.local/bin/claude-usage-status', Path('/usr/bin/claude-usage-status')):
        if path.exists():
            return [str(path), '--fix']
    return None


class Desktop:
    """Keeps its own D-Bus connection: Plasma ties a message with a button to the connection that sent it,
    and notify-send 0.8.8 drops the button and cannot take a message back (2026-12-26)."""
    bus = shown = None
    wait = 20_000    # ms

    def connect(self):
        from gi.repository import Gio, GLib
        self.glib = GLib
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.signal_subscribe(NAME, NAME, 'ActionInvoked', PATH, None, Gio.DBusSignalFlags.NONE, self.clicked)
        threading.Thread(target=GLib.MainLoop().run, daemon=True).start()

    def clicked(self, _bus, _sender, _path, _interface, _signal, parameters):
        shown, key = parameters.unpack()
        command = fix_command()
        if shown == self.shown and key in ('fix', 'default') and command:
            threading.Thread(target=subprocess.run, args=(command,),
                             kwargs=dict(check=False, stdout=subprocess.DEVNULL), daemon=True).start()

    def call(self, method, arguments, reply=None):
        return self.bus.call_sync(NAME, PATH, NAME, method, arguments, reply and self.glib.VariantType(reply), 0, self.wait)

    def show(self, health):
        """True once the message is on the screen. Right after login the desktop may not be ready."""
        if sys.platform == 'darwin':
            return True
        # Stays until it is dismissed, because the person may be away. A Claude outage needs nobody.
        expire = 10_000 if health['calm'] else 0
        try:
            if not self.bus:
                self.connect()
            # Ask something harmless first. A message that times out while the desktop starts is still
            # delivered later, so sending it again would show it twice.
            can = self.call('GetCapabilities', None, '(as)').unpack()[0]
            actions = ['fix', health['button']] if health['button'] and 'actions' in can and fix_command() else []
            hints = {'desktop-entry': self.glib.Variant('s', 'claude-usage')}
            message = ('Claude Usage', 0, 'claude-usage', health['notice'], health['detail'], actions, hints, expire)
            self.shown = self.call('Notify', self.glib.Variant('(susssasa{sv}i)', message), '(u)').unpack()[0]
            return True
        except ImportError:
            tool = shutil.which('notify-send')
            if not tool:
                return True
            return subprocess.run([tool, '--app-name=Claude Usage', '--icon=claude-usage', f'--expire-time={expire}', '--',
                                   health['notice'], health['detail']], check=False).returncode == 0
        except Exception as error:
            print(f'notification: {error}', file=sys.stderr, flush=True)
            return False

    def hide(self):
        if self.shown is None:
            return
        try:
            self.call('CloseNotification', self.glib.Variant('(u)', (self.shown,)))
        except Exception:
            pass    # already dismissed
        self.shown = None


class Notifier:
    def __init__(self, desktop=None):
        self.told = None
        self.desktop = desktop or Desktop()
        self.awake = self.last = None

    def update(self, health, now):
        """Announce a new problem once. Take the message away when it is over."""
        if self.last is None or not 0 <= now-self.last <= 120:
            self.awake = now
        self.last = now
        code = health['code']
        if code == 'browser_closed' and (not health['checked'] or now-self.awake < SETTLE):
            return
        if code == self.told:
            return
        if self.told:
            self.desktop.hide()
        self.told = code if not code or self.desktop.show(health) else None


class Reporter:
    """Keeps health.json, which the panels read, up to date. Its age tells them whether this service runs."""

    def __init__(self, cache, notifier=None):
        self.cache = Path(cache)
        self.path = self.cache.with_name('health.json')
        self.lock = threading.Lock()
        self.notifier = notifier or Notifier()

    def update(self, now):
        with self.lock:
            health = usage_health.verdict(usage_health.load(self.cache), now, True, usage_health.display())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(health))
            os.chmod(tmp, 0o600)
            tmp.replace(self.path)
        return health

    def tick(self, now):
        """The clock's turn. Showing a message can wait for the desktop, so it never holds up a reading."""
        self.notifier.update(self.update(now), now)
