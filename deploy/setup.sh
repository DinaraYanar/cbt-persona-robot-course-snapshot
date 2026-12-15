#!/bin/bash
# Set up the site on a fresh Ubuntu 24.04 server (Natro XCloud). Run once, as root:
#
#     sudo bash setup.sh cbtpersonarobot.com
#
# What it does (and nothing else):
#   1. updates the system and turns on automatic security updates;
#   2. a firewall: only SSH (22), HTTP (80) and HTTPS (443) are open; the site's own port 8000 is not;
#   3. a user "cbt" without administrator rights: the site runs as this user;
#   4. Python, a virtual environment and the exact packages of server/requirements.txt;
#   5. Caddy: HTTPS with a free Let's Encrypt certificate (it renews by itself), in front of the site;
#   6. the service "cbt-site": starts the site by itself, also after a reboot or a crash.
#
# It does NOT copy the code, the keys or the data: see deploy/README.md (steps 3 to 5).
# The keys are typed by the project lead into llm_core/.env on the server, never sent anywhere.
set -euo pipefail

DOMAIN="${1:-}"
if [ -z "$DOMAIN" ]; then
  echo "Usage: sudo bash setup.sh <domain>   (for example cbtpersonarobot.com)"
  exit 1
fi
if [ "$(id -u)" != "0" ]; then
  echo "Run it as root: sudo bash setup.sh $DOMAIN"
  exit 1
fi
. /etc/os-release
if [ "$VERSION_ID" != "24.04" ]; then
  echo "This script is written for Ubuntu 24.04; this server has $PRETTY_NAME. Stopping."
  exit 1
fi

HERE="$(cd "$(dirname "$0")" && pwd)"
SITE_USER=cbt
SITE_HOME=/home/$SITE_USER
REPO=$SITE_HOME/cbt-persona-robot
VENV=$SITE_HOME/venvs/cbt

echo "== 0. Name lookups"
# On the first Natro server (3 Dec 2026) Natro's own DNS servers gave empty answers, so nothing could be
# downloaded. Public resolvers for the server's own lookups (never participant data).
if ! getent hosts github.com >/dev/null; then
  mkdir -p /etc/systemd/resolved.conf.d
  printf '[Resolve]
DNS=1.1.1.1 9.9.9.9
FallbackDNS=8.8.8.8
Domains=~.
' > /etc/systemd/resolved.conf.d/10-public-dns.conf
  systemctl restart systemd-resolved
  sleep 2
fi

echo "== 1. System updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -y -q
apt-get install -y -q unattended-upgrades python3 python3-venv python3-pip git ufw \
  debian-keyring debian-archive-keyring apt-transport-https curl gnupg
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "== 2. Firewall: SSH, HTTP, HTTPS only"
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "== 3. The user '$SITE_USER' (no administrator rights)"
if ! id "$SITE_USER" >/dev/null 2>&1; then
  adduser --disabled-password --gecos "CBT Persona Robot site" "$SITE_USER"
fi
install -d -o "$SITE_USER" -g "$SITE_USER" -m 700 "$SITE_HOME/cbt-data" "$SITE_HOME/venvs"

echo "== 4. Python packages"
sudo -u "$SITE_USER" python3 -m venv "$VENV"
sudo -u "$SITE_USER" "$VENV/bin/pip" install -q --upgrade pip
sudo -u "$SITE_USER" "$VENV/bin/pip" install -q -r "$HERE/../server/requirements.txt"

echo "== 5. Caddy (HTTPS)"
if ! command -v caddy >/dev/null 2>&1; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q
  apt-get install -y -q caddy
fi
sed "s/{DOMAIN}/$DOMAIN/g" "$HERE/Caddyfile" > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile
# validate (run as root) creates the access log as root; Caddy runs as "caddy" and must write it
chown -R caddy:caddy /var/log/caddy
systemctl enable caddy
systemctl reload-or-restart caddy

echo "== 6. The service 'cbt-site'"
install -m 644 "$HERE/cbt-site.service" /etc/systemd/system/cbt-site.service
systemctl daemon-reload
systemctl enable cbt-site

echo
echo "Done. Next (deploy/README.md): the code in $REPO, the keys in $REPO/llm_core/.env,"
echo "the data in $SITE_HOME/cbt-data, then: systemctl start cbt-site"
