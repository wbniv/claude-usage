"""Only synthetic cache data and a simulated TLS connection."""
import importlib.util
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("sender", Path(__file__).resolve().parents[2]/"scripts/claude-usage-homeboard.py")
sender = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sender)


class Sharing(unittest.TestCase):
    def setUp(self):
        self.data = {"_timestamp": 12345, "plan": "private", "_period_lengths": {"Fable": 10080},
                     "meters": [{"label": "Fable", "pct": 0, "reset_minutes": 8000, "spent": "private"},
                                {"label": "private", "pct": 45}, {"label": "Current session", "pct": 28}],
                     "_anthropic_status": {"indicator": "major", "message": "private"}}

    def test_allowlist(self):
        result = sender.report(self.data, 1)
        self.assertNotIn("private", json.dumps(result))
        self.assertTrue(result["incident"])
        self.assertEqual(result["meters"], [
            dict(id="FABLE", used=0, total=100, period=10080, remaining=8000),
            dict(id="SHORT", used=28, total=100, period=0, remaining=-1)])
        for pct in (True, -1, 101, "40"):
            self.data["meters"][0]["pct"] = pct
            with self.assertRaises(ValueError):
                sender.report(self.data, 1)

    def test_local_only(self):
        with patch.object(sender.socket, "create_connection") as connect:
            for host in ("127.0.0.1", "example.org", "203.0.113.1"):
                with self.assertRaises(ValueError):
                    sender.share(host, None, 70, 90, None, {})
            connect.assert_not_called()

    def test_tls_pairing_and_frame(self):
        # A local socket pair exercises both TLS stacks without a network or a real cache.
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(1) as pool:
            key = Path(tmp)/"key.pem"
            cert = Path(tmp)/"cert.pem"
            subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-newkey", "ec",
                            "-pkeyopt", "ec_paramgen_curve:prime256v1", "-subj", "/CN=test",
                            "-keyout", key, "-out", cert], check=True, stderr=subprocess.DEVNULL)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            pairing = Path(tmp)/"pair.json"
            cache = Mock()
            cache.read_text.return_value = json.dumps(self.data)
            credential = None
            for mode in (1, 2):
                server, client = socket.socketpair()
                server.settimeout(5)
                client.settimeout(5)

                def display():
                    with context.wrap_socket(server, server_side=True) as peer:
                        peer.sendall(bytes([mode]))
                        token = sender.receive(peer, 32)
                        peer.sendall(b"\x01")
                        size, = struct.unpack(">I", sender.receive(peer, 4))
                        return token, json.loads(sender.receive(peer, size))

                frame = pool.submit(display)
                saved = json.loads(pairing.read_text()) if mode == 2 else {}
                with patch.object(socket, "create_connection", return_value=client), \
                        patch("builtins.input", side_effect=AssertionError), patch("builtins.print"):
                    sender.share("192.168.1.1", cache, 70, 90, pairing, saved)
                token, data = frame.result()
                self.assertEqual(data, sender.report(self.data, 1))
                if mode == 1:
                    credential = token
                self.assertEqual(credential, token)
                self.assertEqual(pairing.stat().st_mode & 0o777, 0o600)
                self.assertEqual(json.loads(pairing.read_text())["credential"], token.hex())

    def test_reject_replacement_before_sending(self):
        for mode, saved in [(1, {"certificate": "old"}), (2, {"certificate": "old"}), (2, {})]:
            with patch.object(socket, "create_connection"), patch.object(ssl, "SSLContext") as tls:
                cache = Mock()
                stream = tls.return_value.wrap_socket.return_value.__enter__.return_value
                stream.getpeercert.return_value = b"test"
                stream.recv.return_value = bytes([mode])
                with self.assertRaises(ValueError):
                    sender.share("192.168.1.1", cache, 70, 90, None, saved)
                stream.sendall.assert_not_called()
                cache.read_text.assert_not_called()

    def test_first_reading_enables_login_only_after_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "service") as service, \
                patch.object(socket, "create_connection"), patch.object(ssl, "SSLContext") as tls:
            cache = Mock()
            cache.read_text.return_value = json.dumps(self.data)
            stream = tls.return_value.wrap_socket.return_value.__enter__.return_value
            stream.getpeercert.return_value = b"test"
            pairing = Path(tmp)/"pair.json"
            stream.recv.side_effect = [b"\x01", b"\x00"]
            with self.assertRaises(ValueError):
                sender.share("192.168.1.1", cache, 70, 90, pairing, {}, True)
            service.assert_not_called()
            self.assertFalse(pairing.exists())
            stream.recv.side_effect = [b"\x01", b"\x01"]
            sender.share("192.168.1.1", cache, 70, 90, pairing, {}, True)
            self.assertEqual(json.loads(pairing.read_text())["host"], "192.168.1.1")
            self.assertEqual([c.args for c in service.call_args_list], [("enable",), ("restart",)])

    def test_login_and_forget(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "service") as service:
            pairing = Path(tmp)/"pair.json"
            sender.remember(pairing, {"host": "192.168.1.2"})
            args = Mock(forget=False, login=True, pair=None, host=None, warning=70, critical=90,
                        cache=Path.home()/".cache/claude-usage/usage.json")
            sender.run(args, pairing)
            self.assertEqual([c.args for c in service.call_args_list], [("enable",), ("restart",)])
            args.forget = True
            sender.run(args, pairing)
            service.assert_called_with("disable", "--now")
            self.assertFalse(pairing.exists())

    def test_pairing_stops_at_once_when_the_collector_is_signed_out(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "share") as share:
            cache = Path(tmp)/"usage.json"
            args = Mock(forget=False, login=False, pair="192.168.1.1", host=None, warning=70, critical=90, cache=cache)
            now = sender.time.time()
            for observed, failures in ((now-37*3600, 313), (now-21*60, 0), (now, 2)):
                cache.write_text(json.dumps({"_timestamp": observed, "_scrape_fail_count": failures, "meters": []}))
                with self.assertRaises(SystemExit) as stopped:
                    sender.run(args, Path(tmp)/"pair.json")
                self.assertIn("sign in", str(stopped.exception.code))
            share.assert_not_called()
            cache.write_text(json.dumps({"_timestamp": now, "_scrape_fail_count": 0, "meters": []}))
            self.assertIsNone(sender.silence(cache))

    def test_pairing_stops_the_login_sender_before_connecting(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender.subprocess, "run") as command:
            cache = Path(tmp)/"usage.json"
            cache.write_text(json.dumps({"_timestamp": sender.time.time(), "meters": []}))
            args = Mock(forget=False, login=True, pair="192.168.1.1", host=None, warning=70, critical=90,
                        cache=Path.home()/".cache/claude-usage/usage.json")

            def connect(*_):
                self.assertEqual(command.call_args.args[0], ["systemctl", "--user", "stop", sender.UNIT])

            with patch.object(sender, "silence", return_value=None), patch.object(sender, "share", side_effect=connect):
                sender.run(args, Path(tmp)/"pair.json")
            command.assert_called_once()

    def test_no_read_before_acceptance(self):
        with patch.object(socket, "create_connection"), patch.object(ssl, "SSLContext") as tls:
            cache = Mock()
            stream = tls.return_value.wrap_socket.return_value.__enter__.return_value
            stream.getpeercert.return_value = b"test"
            stream.recv.side_effect = [b"\x01", b"\x00"]
            with self.assertRaises(ValueError):
                sender.share("192.168.1.1", cache, 70, 90, None, {})
            cache.read_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
