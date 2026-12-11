#!/usr/bin/env python3
"""Admin commands for the DealPilot server. Run as root on the server.

  serverctl add-device NAME [--daily N]   create a device token (printed once)
  serverctl list                          list devices
  serverctl disable NAME | enable NAME
  serverctl remove NAME
  serverctl set-ark-key                   read the Ark key from the terminal (not echoed)
  serverctl usage [--date YYYY-MM-DD]    per-device model calls and tokens

Changes take effect without restarting the service.
"""

import argparse
import collections
import datetime
import getpass
import grp
import hashlib
import json
import os
import secrets
import sys
import tempfile

CONFIG_DIR = os.environ.get("DEALPILOT_CONFIG_DIR", "/etc/dealpilot")
LOG_PATH = os.environ.get("DEALPILOT_MODEL_LOG", "/var/log/dealpilot/model.jsonl")
GROUP = os.environ.get("DEALPILOT_GROUP", "dealpilot")
DEVICES = os.path.join(CONFIG_DIR, "devices.json")
KEY = os.path.join(CONFIG_DIR, "ark.key")
CHINA = datetime.timezone(datetime.timedelta(hours=8))


def write_private(path, text):
    """Atomically write a file readable by root and the service group only."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o640)
        try:
            os.chown(tmp, 0, grp.getgrnam(GROUP).gr_gid)
        except (KeyError, PermissionError):
            pass  # local testing without the service group
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load_devices():
    try:
        with open(DEVICES, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"devices": {}}


def save_devices(data):
    write_private(DEVICES, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def cmd_add(args):
    data = load_devices()
    if args.name in data["devices"]:
        sys.exit("device %r already exists" % args.name)
    token = "dpd_" + secrets.token_urlsafe(32)
    data["devices"][args.name] = {
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "enabled": True,
        "created_at": datetime.datetime.now(CHINA).isoformat(timespec="seconds"),
        "daily_requests": args.daily,
    }
    save_devices(data)
    print("device:", args.name)
    print("token: ", token)
    print("The token is shown only this once. Only its hash is stored on the server.")


def cmd_list(args):
    for name, d in sorted(load_devices()["devices"].items()):
        print("%-24s %-8s created %s  daily %s" % (
            name, "enabled" if d.get("enabled", True) else "DISABLED", d.get("created_at", "?"),
            d.get("daily_requests") or "default"))


def set_enabled(name, enabled):
    data = load_devices()
    if name not in data["devices"]:
        sys.exit("no device %r" % name)
    data["devices"][name]["enabled"] = enabled
    save_devices(data)
    print("%s %s" % (name, "enabled" if enabled else "disabled"))


def cmd_remove(args):
    data = load_devices()
    if data["devices"].pop(args.name, None) is None:
        sys.exit("no device %r" % args.name)
    save_devices(data)
    print("removed", args.name)


def cmd_set_key(args):
    key = getpass.getpass("Ark API key (not shown): ") if sys.stdin.isatty() else sys.stdin.readline()
    key = key.strip()
    if len(key) < 8 or not all(" " < c <= "~" for c in key):
        sys.exit("that does not look like an API key; nothing was saved")
    write_private(KEY, key + "\n")
    print("Ark key saved (%d characters, ends with ...%s)." % (len(key), key[-4:]))


def cmd_usage(args):
    day = args.date or datetime.datetime.now(CHINA).date().isoformat()
    totals = collections.defaultdict(lambda: collections.Counter())
    paths = [LOG_PATH + ".1", LOG_PATH]
    for path in paths:
        try:
            f = open(path, encoding="utf-8")
        except FileNotFoundError:
            continue
        with f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not r.get("ts", "").startswith(day):
                    continue
                t = totals[r.get("device", "(no device)")]
                t["model_calls"] += 1
                t["status_%s" % r.get("status")] += 1
                for k, v in (r.get("usage") or {}).items():
                    t[k] += v
    if not totals:
        print("no requests on", day)
    for device, t in sorted(totals.items()):
        print(device, dict(t))


def main():
    parser = argparse.ArgumentParser(prog="serverctl")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("add-device"); p.add_argument("name"); p.add_argument("--daily", type=int); p.set_defaults(func=cmd_add)
    sub.add_parser("list").set_defaults(func=cmd_list)
    p = sub.add_parser("disable"); p.add_argument("name"); p.set_defaults(func=lambda a: set_enabled(a.name, False))
    p = sub.add_parser("enable"); p.add_argument("name"); p.set_defaults(func=lambda a: set_enabled(a.name, True))
    p = sub.add_parser("remove"); p.add_argument("name"); p.set_defaults(func=cmd_remove)
    sub.add_parser("set-ark-key").set_defaults(func=cmd_set_key)
    p = sub.add_parser("usage"); p.add_argument("--date"); p.set_defaults(func=cmd_usage)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
