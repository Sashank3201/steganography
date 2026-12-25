#!/usr/bin/env bash
# Turn a new Ubuntu server into the home of this project. It is safe to run this again.
#
#   sudo git clone https://github.com/sashank3201/steganography /opt/steg
#   sudo /opt/steg/deploy/prepare_server.sh demo.example.com

set -euo pipefail

site=${1:-}
if [[ ! $site =~ ^[a-z0-9-]+(\.[a-z0-9-]+)*$ ]]; then
  echo "Which name will the website have? For example: prepare_server.sh demo.example.com"
  exit 1
fi
if [[ $EUID -ne 0 ]]; then
  echo "Please start this with sudo."
  exit 1
fi
if [[ $(uname -m) != x86_64 ]]; then
  echo "This server has an ARM processor. Please rent one with a processor from Intel or AMD. One of"
  echo "the libraries that read JPEG files only exists for those."
  exit 1
fi
cd "$(dirname "$(realpath "$0")")"
home=$(realpath ..)
say() { printf '\n== %s\n' "$*"; }

say "Installing Docker, a firewall and automatic security updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq cron curl docker.io docker-compose-v2 git python3 ufw unattended-upgrades \
  > /dev/null
if [[ ! -e /etc/docker/daemon.json ]]; then
  # Without a limit, the logs grow until the disk is full.
  echo '{"log-driver": "local", "log-opts": {"max-size": "20m", "max-file": "5"}}' \
    > /etc/docker/daemon.json
  systemctl restart docker
fi

say "Closing all doors except SSH and the website"
ufw allow OpenSSH > /dev/null
ufw allow 80/tcp > /dev/null
ufw allow 443 > /dev/null
ufw --force enable

keys=$(getent passwd "${SUDO_USER:-root}" | cut -d: -f6)/.ssh/authorized_keys
if [[ -s $keys ]]; then
  # The first file that sets something wins, so this one has to come before all others.
  printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' \
    > /etc/ssh/sshd_config.d/00-only-keys.conf
  systemctl reload ssh
  echo "From now on, SSH only accepts keys."
else
  echo "You logged in with a password, so SSH still accepts passwords. Everybody can try to guess"
  echo "yours. Add your key to $keys and run this again."
fi

say "Creating the secrets of the service"
if ! id deploy &> /dev/null; then
  useradd --create-home --shell /bin/bash deploy
fi
usermod --append --groups docker deploy
chown --recursive deploy:deploy "$home"
sudo -u deploy python3 create_env.py
if (($(awk '/MemTotal/ {print $2}' /proc/meminfo) < 7000000)); then
  if ! grep -q "^WORKERS=" .env; then
    # Two of the largest images at the same time would need more memory than a small server has.
    printf 'WORKERS=1\nWORKER_MEMORY=2g\n' >> .env
  fi
  if [[ -z $(swapon --show) ]]; then
    # Some room on the disk to fall back on, because two versions run side by side in a release.
    fallocate --length 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile > /dev/null
    swapon /swapfile
    echo "/swapfile none swap sw 0 0" >> /etc/fstab
  fi
fi
for line in "SITE=$site" "COMPOSE_FILE=compose.yaml:compose.prod.yaml"; do
  if grep -q "^${line%%=*}=" .env; then
    sed -i "s|^${line%%=*}=.*|$line|" .env
  else
    echo "$line" >> .env
  fi
done

say "Making a backup every night"
echo "17 2 * * * deploy python3 $home/deploy/backup.py 2>&1 | logger --tag steg-backup" \
  > /etc/cron.d/steg-backup

known=/home/deploy/.ssh/authorized_keys
if [[ -s $known ]]; then
  say "GitHub can already deploy here. To give it a new key, delete $known and run this again."
  exit
fi
folder=$(mktemp --directory)
ssh-keygen -q -t ed25519 -N '' -C 'GitHub deploys with this' -f "$folder/key"
install --directory --mode 700 --owner deploy --group deploy /home/deploy/.ssh
# Whoever has this key can only start release.py. No shell, no files, no tunnels.
echo "restrict,command=\"python3 $home/deploy/release.py\" $(cat "$folder/key.pub")" > "$known"

say "Almost done. Enter this on GitHub, under Settings > Secrets and variables > Actions"
cat << END

New repository variable, SITE:
$site

New repository variable, HOST_KEY:
$site $(cut -d ' ' -f 1,2 /etc/ssh/ssh_host_ed25519_key.pub)

New repository secret, DEPLOY_KEY (all lines of it):
$(cat "$folder/key")

After that, every push that passes all tests goes live by itself.

Now copy $home/deploy/.env into your password manager. Without the master key in there, no
backup can be read and no leak can be traced.
END
shred --remove "$folder/key"
