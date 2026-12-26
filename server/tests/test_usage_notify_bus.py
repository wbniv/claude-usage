"""The real D-Bus path, on a private bus with a stand-in for the desktop."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

pytest.importorskip('gi')

SCRIPT = r'''
import subprocess, sys, threading
from gi.repository import Gio, GLib
sys.path.insert(0, sys.argv[1])
import usage_notify
XML = """<node><interface name='org.freedesktop.Notifications'>
<method name='Notify'><arg direction='in' type='s'/><arg direction='in' type='u'/><arg direction='in' type='s'/>
<arg direction='in' type='s'/><arg direction='in' type='s'/><arg direction='in' type='as'/>
<arg direction='in' type='a{sv}'/><arg direction='in' type='i'/><arg direction='out' type='u'/></method>
<method name='GetCapabilities'><arg direction='out' type='as'/></method>
<method name='CloseNotification'><arg direction='in' type='u'/></method></interface></node>"""
seen, sender, ran = [], [], threading.Event()
def called(bus, who, path, interface, method, arguments, invocation):
    if method == 'GetCapabilities':
        return invocation.return_value(GLib.Variant('(as)', (['actions'],)))
    seen.append((method, arguments.unpack())); sender.append(who)
    invocation.return_value(GLib.Variant('(u)', (7,)) if method == 'Notify' else None)
address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION)
server = Gio.DBusConnection.new_for_address_sync(address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                                                 | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
desktop = usage_notify.Desktop()
health = dict(calm=False, button='Sign in', notice='Signed out', detail='Sign in once.')
usage_notify.fix_command = lambda: ['fix-it']
usage_notify.subprocess = type('S', (), dict(run=lambda command, **_: (seen.append(command), ran.set()), DEVNULL=None))
desktop.wait = 500
assert not desktop.show(health)                      # no desktop yet: try again later
desktop.wait = 20_000
server.register_object('/org/freedesktop/Notifications', Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], called)
server.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'RequestName',
                 GLib.Variant('(su)', ('org.freedesktop.Notifications', 0)), None, 0, 5000)
assert desktop.show(health)
def click(number):
    server.emit_signal(sender[0], '/org/freedesktop/Notifications', 'org.freedesktop.Notifications', 'ActionInvoked',
                       GLib.Variant('(us)', (number, 'fix')))
click(6); click(7)                                   # 6 belongs to another program
assert ran.wait(10)
desktop.hide()
assert [s[0] for s in seen] == ['Notify', 'fix-it', 'CloseNotification'], seen
assert seen[0][1][3:6] == ('Signed out', 'Sign in once.', ['fix', 'Sign in']) and seen[0][1][7] == 0
assert seen[2][1] == (7,) and len(set(sender)) == 1  # Plasma wants both from one connection
print('ok')
'''


@pytest.mark.skipif(not shutil.which('dbus-run-session'), reason='needs dbus-run-session')
def test_message_button_and_removal_on_a_private_bus(tmp_path):
    script = tmp_path/'bus.py'
    script.write_text(SCRIPT)
    result = subprocess.run(['dbus-run-session', '--', sys.executable, script, Path(__file__).resolve().parents[1]],
                            env={**os.environ, 'HOME': str(tmp_path)}, capture_output=True, text=True, timeout=60)
    assert result.stdout.strip() == 'ok', result.stderr
