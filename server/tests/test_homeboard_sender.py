"""Only synthetic cache data and a simulated TLS connection."""
import importlib.util
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location("sender", Path(__file__).resolve().parents[2]/"scripts/claude-usage-homeboard.py")
sender = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sender)


GOOD = {"code": None, "reading": time.time()}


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
                done = threading.Event()
                server.settimeout(5)
                client.settimeout(5)

                def display():
                    with context.wrap_socket(server, server_side=True) as peer:
                        peer.sendall(bytes([mode]))
                        token = sender.receive(peer, 32)
                        peer.sendall(b"\x01")
                        size, = struct.unpack(">I", sender.receive(peer, 4))
                        frame = json.loads(sender.receive(peer, size))
                        done.wait(5)  # the sender gives the display a moment to object before it remembers it
                        return token, frame

                frame = pool.submit(display)
                saved = json.loads(pairing.read_text()) if mode == 2 else {}
                with patch.object(socket, "create_connection", return_value=client), \
                        patch("builtins.input", side_effect=AssertionError), patch.object(sender, "problem", return_value=GOOD):
                    sender.share("192.168.1.1", cache, 70, 90, pairing, saved, True)
                done.set()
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
                with self.assertRaises(sender.Refused) as refused:
                    sender.share("192.168.1.1", cache, 70, 90, None, saved)
                self.assertTrue(refused.exception.final)
                stream.sendall.assert_not_called()
                cache.read_text.assert_not_called()

    def talk(self, replies, pairing, saved=None, health=GOOD):
        """One connection to a display that answers each read with the next reply. None means it stays silent."""
        cache = Mock()
        cache.read_text.return_value = json.dumps(self.data)
        with patch.object(socket, "create_connection"), patch.object(ssl, "SSLContext") as tls, \
                patch.object(sender, "problem", return_value=health):
            stream = tls.return_value.wrap_socket.return_value.__enter__.return_value
            stream.getpeercert.return_value = b"test"
            stream.recv.side_effect = [TimeoutError() if reply is None else reply for reply in replies]
            sender.share("192.168.1.1", cache, 70, 90, pairing, {} if saved is None else saved, True)
        return json.loads(stream.sendall.call_args.args[0][4:])

    def test_only_an_accepted_first_reading_is_remembered(self):
        with tempfile.TemporaryDirectory() as tmp:
            pairing = Path(tmp)/"pair.json"
            for replies, words in (([b"\x01", b"\x00"], "declined"), ([b"\x01", b"\x01", b"\x04"], "clocks"),
                                   ([b"\x01", b"\x01", b"\x05"], "did not understand"), ([b"\x02"], "already connected")):
                with self.assertRaises(sender.Refused) as refused:
                    self.talk(replies, pairing)
                self.assertIn(words, str(refused.exception))
                self.assertFalse(pairing.exists())
            self.talk([b"\x01", b"\x01", None], pairing)
            saved = json.loads(pairing.read_text())
            self.assertEqual(saved["host"], "192.168.1.1")
            with self.assertRaises(sender.Refused) as refused:
                self.talk([b"\x02", b"\x03"], pairing, saved)
            self.assertIn("remembers another computer", str(refused.exception))

    def test_message_names_the_problem_and_nothing_else(self):
        self.data["_problem_url"] = "https://claude.ai/login?private"
        with tempfile.TemporaryDirectory() as tmp:
            for code in [None, *sender.usage_health.WORDS]:
                message = self.talk([b"\x01", b"\x01", None], Path(tmp)/"pair.json", health={"code": code})
                self.assertEqual(message.get("problem"), code)
                self.assertEqual(set(message)-{"problem"}, {"version", "seq", "time", "meters", "warning", "critical", "failures", "incident"})
                self.assertNotRegex(json.dumps(message), "claude.ai|http|private")

    def test_login_and_forget(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "service") as service, patch("builtins.print"):
            pairing, state = Path(tmp)/"pair.json", Path(tmp)/"state.json"
            sender.remember(pairing, {"host": "192.168.1.2"})
            args = Mock(forget=False, login=True, pair=None, host=None, warning=70, critical=90, cache=sender.CACHE, foreground=False)
            sender.run(args, pairing, state)
            self.assertEqual([c.args for c in service.call_args_list], [("enable",), ("restart",)])
            args.forget = True
            state.write_text("{}")
            sender.run(args, pairing, state)
            service.assert_called_with("disable", "--now")
            self.assertFalse(pairing.exists() or state.exists())

    def pair(self, share, health=GOOD, foreground=False):
        """(what the terminal showed, what it stopped with, systemctl calls)"""
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "share", side_effect=share), \
                patch.object(sender, "problem", return_value=health), patch.object(sender.time, "sleep"), \
                patch.object(sender.subprocess, "run") as command, patch("builtins.print") as output:
            args = Mock(forget=False, login=False, pair="192.168.1.21", host=None, warning=70, critical=90,
                        cache=sender.CACHE, foreground=foreground)
            stopped = None
            try:
                sender.pair(args, Path(tmp)/"pair.json")
            except SystemExit as error:
                stopped = error.code
            return "\n".join(str(c.args[0]) for c in output.call_args_list), stopped, [c.args[0][2] for c in command.call_args_list]

    def test_pairing_hands_over_to_the_background_service(self):
        text, stopped, calls = self.pair([ConnectionRefusedError(), ConnectionRefusedError(), None])
        self.assertIsNone(stopped)
        self.assertEqual(calls, ["stop", "enable", "restart"])
        self.assertEqual(text.count("Connect computer"), 1)
        self.assertIn("You can close this window", text)
        self.assertEqual(self.pair([None], foreground=True)[2], ["stop"])

    def test_every_pairing_failure_has_its_own_reason(self):
        signed_out = sender.usage_health.verdict({"_timestamp": 1000, "_scrape_fail_count": 313, "_problem": "signed_out"})
        nobody = OSError(sender.errno.EHOSTUNREACH, "No route to host")
        reasons = [self.pair([AssertionError()], signed_out), self.pair([nobody]), self.pair([TimeoutError()]),
                   self.pair([sender.refusal(sender.CLOCK)]), self.pair([sender.refusal(sender.MESSAGE)]),
                   self.pair([sender.Refused("This TV is already connected to a computer", "x", True)])]
        for (_, stopped, calls), words in zip(reasons, ("Sign in to Claude", "Nothing answers at 192.168.1.21",
                "Nothing answers", "clocks disagree", "did not understand", "already connected")):
            self.assertIn(words, stopped)
            self.assertNotIn("enable", calls)
        self.assertEqual(reasons[0][2], [], "a working background sender is left alone")
        with patch.object(sender.time, "monotonic", side_effect=iter(range(0, 9999, 60))):
            self.assertIn("within 2 minutes", self.pair([ConnectionRefusedError()]*9)[1])

    def test_background_log_has_one_line_for_each_change_and_backs_off(self):
        class Enough(Exception):
            pass
        clock = sender.refusal(sender.CLOCK)
        steps = [ConnectionRefusedError(), ConnectionRefusedError()] + [clock]*8 + ["connected"]
        delays = []

        def share(*_, connected):
            step = steps.pop(0) if steps else None
            if step is None:
                raise Enough
            if step == "connected":
                connected()
                raise ConnectionError
            raise step
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "share", side_effect=share), \
                patch.object(sender.time, "sleep", side_effect=delays.append), patch("builtins.print") as output:
            state = Path(tmp)/"state.json"
            with self.assertRaises(Enough):
                sender.keep(Mock(), None, {"host": "x"}, "192.168.1.20", sender.Log(state))
            self.assertEqual(json.loads(state.read_text())["state"], "waiting")
        self.assertEqual(len(output.call_args_list), 4, "waiting, refused, connected, waiting")
        self.assertEqual(delays[:2], [10, 10])
        self.assertEqual(delays[2:10], [10, 20, 40, 80, 160, 300, 300, 300])

    def test_final_refusal_stops_so_another_computer_can_connect(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "share", side_effect=sender.refusal(sender.FORGOTTEN)), \
                patch("builtins.print"), self.assertRaises(SystemExit) as stopped:
            sender.keep(Mock(), None, {"host": "x"}, "192.168.1.20", sender.Log(Path(tmp)/"state.json"))
        self.assertEqual(stopped.exception.code, 1)

    def test_only_one_background_sender(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sender, "keep") as keep, patch("builtins.print"):
            pairing, state = Path(tmp)/"pair.json", Path(tmp)/"state.json"
            sender.remember(pairing, {"host": "192.168.1.2"})
            args = Mock(forget=False, login=False, pair=None, host=None, foreground=False)
            keep.side_effect = lambda *_: sender.run(args, pairing, state)
            with self.assertRaises(SystemExit) as stopped:
                sender.run(args, pairing, state)
            self.assertIn("already runs", stopped.exception.code)

    def test_no_read_before_acceptance(self):
        with patch.object(socket, "create_connection"), patch.object(ssl, "SSLContext") as tls:
            cache = Mock()
            stream = tls.return_value.wrap_socket.return_value.__enter__.return_value
            stream.getpeercert.return_value = b"test"
            stream.recv.side_effect = [b"\x01", b"\x00"]
            with self.assertRaises(sender.Refused):
                sender.share("192.168.1.1", cache, 70, 90, None, {})
            cache.read_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
