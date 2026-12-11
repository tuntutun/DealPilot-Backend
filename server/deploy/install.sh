#!/usr/bin/env bash
# One-time (and idempotent) host setup for the DealPilot server on Ubuntu 24.04.
# Run as root. Releases themselves are installed by dealpilot-deploy (from CI).
#
#   bash install.sh <deploy-public-key-file>
#
# Keeps existing configuration, device tokens, data, and the TLS key (the app pins
# that key). If the earlier model-relay is present, its Ark key and TLS key are
# taken over and the relay is stopped.
set -euo pipefail

DEPLOY_PUBKEY="${1:?usage: install.sh <deploy-public-key-file>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PUBLIC_IP="${PUBLIC_IP:-115.190.223.196}"
PORT="${PORT:-8443}"

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nginx python3-pil

id dealpilot >/dev/null 2>&1 || useradd --system --home-dir /var/lib/dealpilot --shell /usr/sbin/nologin dealpilot
id deploy >/dev/null 2>&1 || useradd --create-home --shell /bin/bash deploy

install -d -m 755 /opt/dealpilot /opt/dealpilot/releases
install -d -m 750 -o root -g dealpilot /etc/dealpilot
install -d -m 700 -o root -g root /etc/dealpilot/tls
install -d -m 750 -o dealpilot -g dealpilot /var/lib/dealpilot /var/lib/dealpilot/devices /var/log/dealpilot

# Take over the model relay's key and certificate (the app pins this TLS key).
if [ -d /etc/model-relay ]; then
  [ -f /etc/dealpilot/ark.key ] || install -m 640 -o root -g dealpilot /etc/model-relay/ark.key /etc/dealpilot/ark.key
  [ -f /etc/dealpilot/tls/key.pem ] || install -m 600 /etc/model-relay/tls/key.pem /etc/dealpilot/tls/key.pem
  [ -f /etc/dealpilot/tls/cert.pem ] || install -m 644 /etc/model-relay/tls/cert.pem /etc/dealpilot/tls/cert.pem
  systemctl disable --now model-relay 2>/dev/null || true
  rm -f /etc/nginx/conf.d/model-relay.conf
fi
if [ ! -f /etc/dealpilot/tls/key.pem ]; then
  openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:prime256v1 -out /etc/dealpilot/tls/key.pem
  chmod 600 /etc/dealpilot/tls/key.pem
fi
if [ ! -f /etc/dealpilot/tls/cert.pem ]; then
  openssl req -x509 -new -key /etc/dealpilot/tls/key.pem -days 825 -subj "/CN=dealpilot-server" \
    -addext "subjectAltName=IP:$PUBLIC_IP" -addext "basicConstraints=critical,CA:FALSE" \
    -addext "extendedKeyUsage=serverAuth" -out /etc/dealpilot/tls/cert.pem
fi
[ -f /etc/dealpilot/devices.json ] || { echo '{"devices": {}}' > /etc/dealpilot/devices.json; }
[ -f /etc/dealpilot/server.json ] || cat > /etc/dealpilot/server.json <<EOF
{
  "model": "doubao-seed-2-1-lite-260915",
  "public_origin": "https://$PUBLIC_IP:$PORT",
  "data_dir": "/var/lib/dealpilot/devices",
  "log_dir": "/var/log/dealpilot",
  "listen": "127.0.0.1:8790"
}
EOF
chown root:dealpilot /etc/dealpilot/devices.json /etc/dealpilot/server.json
chmod 640 /etc/dealpilot/devices.json /etc/dealpilot/server.json

install -m 755 "$HERE/dealpilot-deploy" /usr/local/sbin/dealpilot-deploy
install -m 644 "$HERE/dealpilot-server.service" /etc/systemd/system/dealpilot-server.service
sed "s/__PORT__/$PORT/" "$HERE/nginx-dealpilot.conf" > /etc/nginx/conf.d/dealpilot.conf
install -m 644 "$HERE/logrotate" /etc/logrotate.d/dealpilot
rm -f /etc/nginx/sites-enabled/default

# CI deploys as `deploy`, which may run exactly one command: dealpilot-deploy.
install -d -m 700 -o deploy -g deploy /home/deploy/.ssh
# sudo drops SSH_ORIGINAL_COMMAND, so the commit is passed as the argument (validated by the script).
printf 'restrict,command="sudo /usr/local/sbin/dealpilot-deploy \\"$SSH_ORIGINAL_COMMAND\\"" %s\n' "$(cat "$DEPLOY_PUBKEY")" > /home/deploy/.ssh/authorized_keys
chown deploy:deploy /home/deploy/.ssh/authorized_keys; chmod 600 /home/deploy/.ssh/authorized_keys
echo 'deploy ALL=(root) NOPASSWD: /usr/local/sbin/dealpilot-deploy' > /etc/sudoers.d/dealpilot-deploy
chmod 440 /etc/sudoers.d/dealpilot-deploy
visudo -cf /etc/sudoers.d/dealpilot-deploy

systemctl daemon-reload
systemctl enable dealpilot-server
nginx -t && systemctl enable nginx && (systemctl reload nginx || systemctl restart nginx)
echo "pin: sha256/$(openssl x509 -in /etc/dealpilot/tls/cert.pem -pubkey -noout | openssl pkey -pubin -outform der | openssl dgst -sha256 -binary | base64)"
