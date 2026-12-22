# DealPilot server

From 0.6.0 the shopping kernel no longer runs inside the APK. The same Python code
(`app/src/main/python` + `kernel/` with the locked Algorithm and Frontend) runs on
the DealPilot server, one process per phone. The phone keeps only what has to be on
the phone: accessibility reading, screenshots, taps and typing, OCR, and the overlay.
The Doubao (Ark) key exists only on the server.

```
phone (Kotlin)                                server
───────────────                               ─────────────────────────────────────────────
RemotePhoneLink ── POST /v1/device/poll ───▶  gateway ──▶ worker (one per device)
   NativeBridge ◀── requests (observe, execute, …)          mobile_host + kernel, RemoteBridge
                 ── POST /v1/device/reply ─▶                  model calls → Ark (server key)
MobileController ── POST /v1/device/call ──▶  status / control_task / message_task / …
MainActivity WebView ── HTTPS (cookie) ─────▶ workbench, proxied to the worker
```

- **Same kernel, different bridge.** The kernel still calls `bridge.request(method, json)`.
  On the server that is `RemoteBridge`: `model` / `cancel` / `info` are answered on the
  server (the Ark transport is a port of the former `DoubaoRequests.kt`), everything else
  is queued for the phone and answered through the long poll.
- **Files.** Request paths are relative to the device's data directory and land under the
  phone's `files/mobile-data` with the same names. Screenshots come back with the reply;
  server-made images (OCR crops) go to the phone with the request.
- **Actions are never resent.** A request that was delivered but not answered in time
  returns without `sent`, so the kernel treats the action as uncertain and observes again.
  A request that never reached the phone returns `sent: false`.
- **Auth.** One token per phone (`serverctl add-device`), stored on the server as a sha256.
  The app sends it as `Authorization: Bearer` and as the WebView's `dp_mobile_session` cookie.
- **TLS.** Self-signed until the server has a filed domain. The app trusts only the public-key
  pin in `app/build.gradle.kts` (`DEALPILOT_SERVER_PIN`). Renew the certificate with the
  same key (`/etc/dealpilot/tls/key.pem`) so the pin stays valid.

## Layout on the server

| Path | What |
|---|---|
| `/opt/dealpilot/releases/<commit>` | one release per commit; `/opt/dealpilot/current` points at the live one |
| `/etc/dealpilot/server.json` | model, public origin, directories |
| `/etc/dealpilot/ark.key` | Ark key (`serverctl set-ark-key`) |
| `/etc/dealpilot/devices.json` | device token hashes |
| `/var/lib/dealpilot/devices/<name>/mobile-data` | each phone's tasks, screenshots, experience library |
| `/var/lib/dealpilot/devices/<name>/mobile-data/compare-runs/<task>` | one floating cart comparison: `run.json` (stores, checkpoint, cart operations, end) and, per model call, `call-NN.json` (input, instructions, schema, raw output, accepted result or reason) with the product crops sent (`call-NN-K.jpg`); never full screens; the last 40 runs per phone are kept |
| `/var/log/dealpilot/model.jsonl` | one line per model call: device, role, status, ms, tokens (no content) |
| `/var/log/dealpilot/gateway.jsonl` | worker starts/exits and app calls |
| `/var/log/dealpilot/bridge.jsonl` | one line per phone round trip: method, queue/phone/total ms, upload bytes, capture `stages_ms` |

Service: `systemctl status dealpilot-server` (gateway; workers are its children).
nginx terminates TLS on 8443 and proxies to `127.0.0.1:8790`.

## Operations (root on the server)

```
python3 /opt/dealpilot/current/server/serverctl.py add-device <name>   # token shown once
python3 /opt/dealpilot/current/server/serverctl.py list | disable <name> | enable <name> | remove <name>
python3 /opt/dealpilot/current/server/serverctl.py set-ark-key          # not echoed
python3 /opt/dealpilot/current/server/serverctl.py usage [--date YYYY-MM-DD]
```

## Deployment

GitHub Actions (`.github/workflows/server.yml`): every push to `test` runs the kernel and
server tests, packs the release for that commit (`tools/server_release.py`) and sends it
over SSH to `dealpilot-deploy`, which installs it, restarts the service, checks
`/healthz` and rolls back to the previous release if the check fails. `workflow_dispatch`
redeploys any commit that is on `test`.

The deploy key may run only `dealpilot-deploy` (forced command in
`/home/deploy/.ssh/authorized_keys`). Repository secrets:
`DEALPILOT_DEPLOY_KEY` (private key), `DEALPILOT_DEPLOY_HOST`, `DEALPILOT_DEPLOY_KNOWN_HOSTS`.

One-time host setup: `PUBLIC_IP=<ip> bash server/deploy/install.sh <deploy-key.pub>` as root.

## Tests

```
python3 tools/prepare_dependencies.py
python3 -m unittest discover -s server/tests -v
```

They start the gateway and a real worker with the kernel, a fake phone that long-polls like
`RemotePhoneLink`, and a fake Ark.
