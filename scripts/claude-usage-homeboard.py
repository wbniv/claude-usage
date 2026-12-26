#!/usr/bin/env python3
"""Send only allowlisted Claude Usage meters to one explicitly approved display."""
import argparse
import errno
import fcntl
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

for folder in (Path(__file__).resolve().parent.parent/"server",
               Path(os.environ.get("XDG_DATA_HOME") or Path.home()/".local/share")/"claude-usage",
               Path("/usr/share/claude-usage")):
    if (folder/"usage_health.py").exists():
        sys.path.insert(0, str(folder))
        break
import usage_health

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


def report(data, seq, warning=70, critical=90, problem=None):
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
    # The name of the problem only, and only while there is one. Never an address, account or page text.
    return dict(**({"problem": problem} if problem else {}), version=1, seq=seq, time=int(timestamp*1000), warning=integer(warning, 0, 100),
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
PAIRING = usage_health.PAIRING
STATE = usage_health.SENDER
CACHE = usage_health.CACHE

# What the display answers. Homeboard's UsageLink has the same numbers.
OPEN, KNOWN, FORGOTTEN, CLOCK, MESSAGE = 1, 2, 3, 4, 5
AGAIN = "On the TV, open Claude usage and choose Connect computer. Then run claude-usage-homeboard --pair TV_ADDRESS."


class Refused(Exception):
    """The display said no. `final` means trying again cannot help and could take another computer's place."""
    def __init__(self, short, advice, final=False):
        super().__init__(f"{short}.\n  {advice}")
        self.short, self.final = short, final


def refusal(code):
    if code == CLOCK:
        return Refused("The TV refused the reading: the clocks disagree", "Check the date and time on the TV and this computer.")
    if code == MESSAGE:
        return Refused("The TV did not understand the reading", "Update Homeboard on the TV and Claude Usage on this computer.")
    if code == FORGOTTEN:
        return Refused("The TV remembers another computer", AGAIN, True)
    return Refused("The TV declined", AGAIN, True)


def local_address(host):
    address = ipaddress.IPv4Address(host)
    if not any(address in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError(f"{address} is not on a home network")
    return str(address)


def remember(path, record):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(record, tmp)
    os.replace(tmp.name, path)


UNIT = "claude-usage-homeboard.service"


def service(*args):
    subprocess.run(["systemctl", "--user", *args, UNIT], check=True)


def problem(cache):
    """The same verdict the desktop shows. The service proves it is running by keeping health.json fresh."""
    now = time.time()
    running = cache != CACHE or now-usage_health.load(cache.with_name("health.json")).get("at", 0) < 180
    return usage_health.verdict(json.loads(cache.read_text(encoding="utf-8")), now, running)


def answer(stream, seconds):
    """Wait for the display to object. It stays silent while all is well."""
    stream.settimeout(seconds)
    try:
        reply = stream.recv(1)
    except TimeoutError:
        return
    except OSError:
        reply = b""
    if not reply:
        raise ConnectionError("Display disconnected")
    raise refusal(reply[0])


def share(host, cache, warning, critical, pairing, saved, once=False, connected=lambda: None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # Pin this display's own certificate after first use.
    with socket.create_connection((local_address(host), PORT), 8) as raw, context.wrap_socket(raw) as stream:
        certificate = hashlib.sha256(stream.getpeercert(binary_form=True)).hexdigest()
        mode = receive(stream, 1)[0]
        if not saved:
            if mode != OPEN:
                raise Refused("This TV is already connected to a computer",
                              "On the TV, open Claude usage, choose Stop sharing, then Connect computer, and run this again.", True)
            credential = secrets.token_bytes(32)
        else:
            if certificate != saved["certificate"]:
                raise Refused(f"A different TV answers at {host}", AGAIN, True)
            if mode != KNOWN:
                raise Refused("The TV has stopped sharing", AGAIN, True)
            credential = bytes.fromhex(saved["credential"])
            if len(credential) != 32:
                raise ValueError("Invalid saved pairing")
        stream.sendall(credential)
        accepted = receive(stream, 1)[0]
        if accepted != 1:
            raise refusal(accepted)
        seq = 0
        while True:
            seq += 1
            message = report(json.loads(cache.read_text(encoding="utf-8")), seq, warning, critical, problem(cache)["code"])
            body = json.dumps(message, separators=(",", ":")).encode("ascii")
            stream.sendall(struct.pack(">I", len(body)) + body)
            if seq == 1:
                answer(stream, 2)  # A refused first reading must not be remembered as a pairing.
                if not saved:
                    saved.update(host=host, certificate=certificate, credential=credential.hex())
                    remember(pairing, saved)
                elif host != saved["host"]:
                    saved["host"] = host
                    remember(pairing, saved)
                connected()
                if once:
                    return
            answer(stream, 15)


class Log:
    """One line for each change, and a small file that lets claude-usage-status say how sharing is going."""
    def __init__(self, path):
        self.path, self.last = path, None

    def __call__(self, state, text, line=None):
        if (state, text) == self.last:
            return
        self.last = (state, text)
        print(line or text, flush=True)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(dict(pid=os.getpid(), state=state, text=text, at=int(time.time()))))
            tmp.replace(self.path)
        except OSError:
            pass


def unreachable(error):
    return error.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT, errno.EHOSTDOWN) or isinstance(error, TimeoutError)


def pair(args, pairing):
    """Check the reading, then the address, then wait for the TV. Afterwards the background service takes over."""
    host = local_address(args.pair)
    health = problem(args.cache)
    if health["code"]:
        sys.exit(f"✗ {health['title']}.\n  {health['detail']}\n  Then connect again.")
    print("✓ A reading from " + usage_health.ago(health["reading"], time.time()))
    # A running background sender would answer the TV first, with the pairing being replaced.
    subprocess.run(["systemctl", "--user", "stop", UNIT], check=False, stderr=subprocess.DEVNULL)
    saved, deadline, waiting = {}, time.monotonic()+120, False
    while True:
        # The TV takes one connection only, so the first real attempt is also the test of the address.
        try:
            share(host, args.cache, args.warning, args.critical, pairing, saved, True)
            break
        except Refused as error:
            sys.exit(f"✗ {error}")
        except ConnectionRefusedError:
            if not waiting:
                print(f"✓ Something answers at {host}\n→ On the TV, open Claude usage and choose Connect computer. "
                      "Pair only on a trusted network.", flush=True)
            waiting = True
        except (ConnectionError, ssl.SSLError):
            pass
        except OSError as error:
            if not unreachable(error):
                raise
            if not waiting:
                sys.exit(f"✗ Nothing answers at {host}.\n  Check the address on the TV’s Connect computer screen, "
                         "and that both are on the same network.")
        left = int(deadline-time.monotonic())
        if left <= 0:
            sys.exit("✗ The TV did not start connecting within 2 minutes.\n  Check the address on its Connect computer screen, then run this again.")
        if sys.stdout.isatty():
            print(f"\r  {left//60}:{left%60:02d} left ", end="", flush=True)
        time.sleep(1)
    if sys.stdout.isatty():
        print("\r", end="")
    if args.foreground:
        print("✓ Connected. Keep this window open.")
        return saved
    service("enable")
    service("restart")
    print("✓ Connected. This computer reconnects by itself after you log in. You can close this window.")
    return None


def run(args, pairing=PAIRING, state=STATE):
    if args.forget:
        service("disable", "--now")
        pairing.unlink(missing_ok=True)
        state.unlink(missing_ok=True)
        print("Computer pairing removed. Choose Stop sharing on the TV too.")
        return
    if not args.foreground and (args.pair or args.login) and (args.cache != CACHE or args.warning != 70 or args.critical != 90):
        sys.exit("The background service uses the default cache and thresholds. Add --foreground to use others.")
    if args.pair:
        saved = pair(args, pairing)
        if saved is None:
            return
    else:
        if not pairing.exists():
            sys.exit("No TV is connected yet. " + AGAIN)
        saved = json.loads(pairing.read_text())
        if not saved:
            sys.exit("The saved pairing is damaged. " + AGAIN)
    host = local_address(args.host or saved["host"])
    if args.login:
        if args.host:
            saved["host"] = host
            remember(pairing, saved)
        service("enable")
        service("restart")
        print("Sharing runs in the background and starts when you log in.")
        return
    # Two senders would keep taking the TV from each other.
    state.parent.mkdir(parents=True, exist_ok=True)
    with open(state.with_suffix(".lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("Sharing already runs in the background. Check it with claude-usage-status.")
        keep(args, pairing, saved, host, Log(state))


def keep(args, pairing, saved, host, log):
    refusals = 0
    log("waiting", f"Not answering, {host}", f"Waiting for the TV at {host}.")
    while True:
        started, delay = time.monotonic(), 10
        try:
            share(host, args.cache, args.warning, args.critical, pairing, saved,
                  connected=lambda: log("connected", f"Connected, {host}"))
        except Refused as error:
            log("refused", error.short, str(error))
            if error.final:
                sys.exit(1)
            refusals += 1
            delay = min(300, 5*2**refusals)
        except (KeyError, json.JSONDecodeError, FileNotFoundError):
            log("waiting", "No reading to send yet")
        except (ConnectionError, ssl.SSLError) as error:
            # A break after a while is a TV that went to sleep. At once, again and again, is a refusal without words.
            refusals = refusals+1 if not isinstance(error, ConnectionRefusedError) and time.monotonic()-started < 30 else 0
            delay = min(300, 2**refusals) if refusals else 10
            log("waiting", f"Not answering, {host}")
        except OSError as error:
            if not unreachable(error):
                raise
            log("waiting", f"Not answering, {host}")
        time.sleep(delay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--setup", action="store_true", help="Set up sharing from the desktop menu")
    group.add_argument("--pair", metavar="TV_IP", help="Remember the first display at this address on a trusted LAN")
    group.add_argument("--host", metavar="TV_IP", help="Reach the remembered display at a new address")
    group.add_argument("--forget", action="store_true", help="Remove this computer's saved display")
    parser.add_argument("--login", action="store_true", help="Share with the remembered display in the background, now and at login")
    parser.add_argument("--foreground", action="store_true", help="With --pair, keep sending from this window instead of the background service")
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--warning", type=int, default=70)
    parser.add_argument("--critical", type=int, default=90)
    options = parser.parse_args()
    try:
        if options.setup:
            print("On your TV open Claude usage and choose Connect computer.")
            print("Use a trusted network. Everyone at the TV can see your limits. Sharing starts at login.")
            print("Enter the TV address once, or type STOP to forget the saved TV and disable sharing.")
            typed = input("TV address (blank to cancel): ").strip()
            if not typed:
                sys.exit(0)
            if typed.upper() == "STOP":
                options.forget = True
            else:
                options.pair = typed
        run(options)
    except KeyboardInterrupt:
        print("Sender paused.")
    except (FileNotFoundError, json.JSONDecodeError):
        print("There is no usage reading or saved TV that can be read. Run claude-usage-status.", file=sys.stderr)
        sys.exit(75)
    except subprocess.CalledProcessError:
        print("Could not change login startup. Check the systemd user session.", file=sys.stderr)
        sys.exit(1)
    except SystemExit as error:
        if options.setup and isinstance(error.code, str):
            print(error.code, file=sys.stderr)
            sys.exit(1)
        raise
    except ipaddress.AddressValueError:
        print("✗ That is not an address. Enter the numbers the TV shows, for example 192.168.1.20.", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, EOFError, OverflowError) as error:
        print(f"✗ Sharing stopped: {error or type(error).__name__}.\n  Run claude-usage-status to check this computer.", file=sys.stderr)
        sys.exit(1)
    finally:
        if options.setup and sys.stdin.isatty():
            time.sleep(4)
