#!/usr/bin/env python3
"""Send only allowlisted Claude Usage meters to one explicitly approved display."""
import argparse
import errno
import hashlib
import ipaddress
import json
import math
import os
import secrets
import tempfile
from pathlib import Path
import socket
import ssl
import struct
import subprocess
import sys
import time

LABELS = {
    "all models": "WEEK", "current session": "SHORT", "5-hour limit": "SHORT",
    "claude design": "DESIGN", "daily routine runs": "RUNS",
}
for model in ("Fable", "Sonnet", "Haiku", "Opus"):
    for suffix in ("", " only", " usage"):
        LABELS[model.lower() + suffix] = model.upper()


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Invalid meter")
    return value


def report(data, seq, warning=70, critical=90):
    timestamp = data["_timestamp"]
    if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
        raise ValueError("Missing observation time")
    periods = data.get("_period_lengths", {})
    meters = {}
    for meter in data["meters"]:
        label = meter["label"]
        name = LABELS.get(label.strip().lower())
        if not name:
            continue
        if name in meters:
            raise ValueError("Duplicate meter")
        runs = name == "RUNS"
        remaining = meter.get("reset_minutes")
        meters[name] = dict(id=name, used=integer(meter["count"] if runs else meter["pct"],
                                                  0, 1_000_000 if runs else 100),
                            total=integer(meter.get("total", 0), 0, 1_000_000) if runs else 100,
                            period=integer(periods.get(label, 0), 0, 44640),
                            remaining=-1 if remaining is None else integer(remaining, 0, 44640))
    status = data.get("_anthropic_status") or {}
    return dict(version=1, seq=seq, time=int(timestamp*1000), warning=integer(warning, 0, 100),
                critical=integer(critical, warning, 100), meters=list(meters.values()),
                failures=min(2, integer(data.get("_scrape_fail_count", 0), 0, 1_000_000)),
                incident=bool((status.get("indicator") or "none") != "none" or
                              (status.get("claude_ai_component_status") or "operational") != "operational"))


def receive(stream, count):
    result = bytearray()
    while len(result) < count:
        part = stream.recv(count-len(result))
        if not part:
            raise ConnectionError("Display disconnected")
        result.extend(part)
    return result


PORT = 42769
PAIRING = Path.home()/".local/state/homeboard-tv/claude-display.json"


def local_address(host):
    address = ipaddress.IPv4Address(host)
    if not any(address in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Local network only")
    return str(address)


def remember(path, record):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(record, tmp)
    os.replace(tmp.name, path)


UNIT = "claude-usage-homeboard.service"


def service(*args):
    subprocess.run(["systemctl", "--user", *args, UNIT], check=True)


def share(host, cache, warning, critical, pairing, saved, login=False):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # Pin this display's own certificate after first use.
    with socket.create_connection((local_address(host), PORT), 8) as raw, context.wrap_socket(raw) as stream:
        certificate = hashlib.sha256(stream.getpeercert(binary_form=True)).hexdigest()
        mode = receive(stream, 1)
        if not saved:
            if mode != b'\x01':
                raise ValueError("This TV already has a computer. Choose Stop sharing before pairing again.")
            credential = secrets.token_bytes(32)
        else:
            if mode != b'\x02' or certificate != saved["certificate"]:
                raise ValueError("Different display or pairing cleared. Start a new pairing to share again.")
            credential = bytes.fromhex(saved["credential"])
            if len(credential) != 32:
                raise ValueError("Invalid saved pairing")
        stream.sendall(credential)
        if receive(stream, 1) != b'\x01':
            raise ValueError("Display declined pairing")
        seq = 0
        while True:
            seq += 1
            message = report(json.loads(cache.read_text(encoding="utf-8")), seq, warning, critical)
            body = json.dumps(message, separators=(",", ":")).encode("ascii")
            stream.sendall(struct.pack(">I", len(body)) + body)
            if seq == 1:
                if not saved:
                    saved.update(host=host, certificate=certificate, credential=credential.hex())
                    remember(pairing, saved)
                elif host != saved["host"]:
                    saved["host"] = host
                    remember(pairing, saved)
                if login:
                    service("enable")
                    service("restart")
                    print("Homeboard will reconnect at login. Run claude-usage-homeboard --forget to stop.")
                    return
                print("Sharing. Homeboard will reconnect automatically. Ctrl+C pauses the sender.", flush=True)
            stream.settimeout(15)
            try:
                stream.recv(1)
                return
            except socket.timeout:
                pass


def silence(cache):
    """Why the display would show no numbers, or None while the collector is working."""
    data = json.loads(cache.read_text(encoding="utf-8"))
    if time.time()-data["_timestamp"] < 20*60 and data.get("_scrape_fail_count", 0) < 2:
        return None
    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(data["_timestamp"]))
    return (f"No new Claude usage since {since}. Open https://claude.ai/settings/usage in the browser that has the "
            "Claude Usage extension and sign in if it asks.")


def run(args, pairing=PAIRING):
    if args.forget:
        service("disable", "--now")
        pairing.unlink(missing_ok=True)
        print("Computer pairing removed. Choose Stop sharing on the TV too.")
        return
    if args.login and (args.cache != Path.home()/".cache/claude-usage/usage.json" or
                       args.warning != 70 or args.critical != 90):
        sys.exit("Login sharing uses the default cache and thresholds.")
    saved = {}
    if args.pair:
        host = local_address(args.pair)
        problem = silence(args.cache)
        if problem:
            sys.exit(problem + " Then pair again.")
        # A running login sender would answer the TV first, with the pairing being replaced.
        subprocess.run(["systemctl", "--user", "stop", UNIT], check=False, stderr=subprocess.DEVNULL)
        print("Choose Connect computer on this TV. Pair only on a trusted network.")
        deadline = time.monotonic()+120
    else:
        if not pairing.exists():
            sys.exit("Choose Connect computer on the TV and run the command shown there once.")
        saved = json.loads(pairing.read_text())
        if not saved:
            sys.exit("Invalid pairing. Pair again.")
        host = local_address(args.host or saved["host"])
        if args.login and not args.host:
            service("enable")
            service("restart")
            return
        problem = silence(args.cache)
        if problem:
            print(problem, flush=True)
    print("Waiting for Homeboard. Stop before switching accounts.", flush=True)
    delay = 1
    while True:
        try:
            share(host, args.cache, args.warning, args.critical, pairing, saved, args.login)
            if args.login:
                return
            delay = 1
        except (ConnectionError, socket.timeout, ssl.SSLError):
            pass
        except OSError as error:
            if error.filename or error.errno not in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT):
                raise
        if not saved and time.monotonic() >= deadline:
            sys.exit("Timed out. Choose Connect computer on the TV and try again.")
        time.sleep(delay)
        delay = min(delay*2, 10 if saved else 3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--setup", action="store_true", help="Set up sharing from the desktop menu")
    group.add_argument("--pair", metavar="TV_IP", help="Remember the first display at this address on a trusted LAN")
    group.add_argument("--host", metavar="TV_IP", help="Reach the remembered display at a new address")
    group.add_argument("--forget", action="store_true", help="Remove this computer's saved display")
    parser.add_argument("--login", action="store_true", help="Start automatically at login after pairing")
    parser.add_argument("--cache", type=Path, default=Path.home()/".cache/claude-usage/usage.json")
    parser.add_argument("--warning", type=int, default=70)
    parser.add_argument("--critical", type=int, default=90)
    options = parser.parse_args()
    try:
        if options.setup:
            print("On your TV open Claude usage and choose Connect computer.")
            print("Use a trusted network. Everyone at the TV can see your limits. Sharing starts at login.")
            print("Enter the TV address once, or type STOP to forget the saved TV and disable sharing.")
            answer = input("TV address (blank to cancel): ").strip()
            if not answer:
                sys.exit(0)
            if answer.upper() == "STOP":
                options.forget = True
            else:
                options.pair = answer
                options.login = True
        run(options)
    except KeyboardInterrupt:
        print("Sender paused.")
    except (FileNotFoundError, json.JSONDecodeError):
        print("Missing cache or invalid saved settings. Check Claude Usage.", file=sys.stderr)
        sys.exit(75)
    except subprocess.CalledProcessError:
        print("Could not change login startup. Check the systemd user session.", file=sys.stderr)
        sys.exit(1)
    except SystemExit as error:
        if options.setup and isinstance(error.code, str):
            print(error.code, file=sys.stderr)
            sys.exit(1)
        raise
    except (OSError, ValueError, TypeError, KeyError, AttributeError, EOFError, OverflowError):
        print("Sharing stopped. Check the TV address and Claude Usage. To replace a pairing, stop sharing on the TV first.", file=sys.stderr)
        sys.exit(1)
    finally:
        if options.setup and sys.stdin.isatty():
            time.sleep(4)
