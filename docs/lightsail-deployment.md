# Living Evidence Lightsail deployment

## Deployment target

- Instance: `trialrecruit-demo` in `us-east-2a`
- Public URL: `https://livingevidence.3-143-195-61.sslip.io/`
- Application listener: `127.0.0.1:8010`
- Application root: `/srv/living-evidence`
- Configuration: `/etc/living-evidence/config.json`
- Service: `living-evidence.service`
- Reverse proxy: the existing host-network Caddy container

The application uses a dedicated service account, port, directories, and systemd unit. Caddy routes the Living Evidence and TrialRecruit hostnames to their respective loopback ports.

## Current deployment record

- Deployed: 2026-10-24
- Branch: `checkpoint-import-and-ui-integration-2026-10`
- Commit: `6c1a64c898e78dde9ff889385cacec4a961b3944`
- Source archive SHA-256: `4ce5d7c986cebc6115c2724c7df99352d4554bf724bbe75d9fe272b0779ec40a`
- Imported store: `/srv/living-evidence/stores/glp1-cancer-imported`
- Imported local checkpoint: `normalize/v1`, sourced from `normalize/v8`
- Imported counts: 109 studies and 1,663 claims
- Bundle SHA-256: `fc856534775df1f43a7509fed2dc327d1089c1cb33de0ec88d77ed7ce9b34d56`
- Completion Gate: blocked by 9 claims missing required PICO codes and 425 pending semantic-proposal adjudications
- First verified backup: `/srv/living-evidence/backups/living-evidence-data-20261022T161800Z.tar.gz`
- Online imported-state acceptance: Overview, Extract, Normalize, and Review
  returned HTTP 200; review-page generation returned HTTP 303; the Interface
  reported 109 studies, 1,663 claims, technical normalization completion, and
  the recorded 9/425 Completion Gate findings.

## Preflight

Run these commands before installation:

```bash
df -h /
free -h
sudo ss -lntp
docker stats --no-stream
```

Port `8010` must be available. Keep ports `8010`, `5433`, `27017`, and `6379` closed at the Lightsail firewall.

## Install or update the application

Create the application root and clone the deployment branch:

```bash
sudo apt-get update
sudo apt-get install -y git python3-venv
sudo install -d -o ubuntu -g ubuntu -m 0755 /srv/living-evidence
git clone --branch checkpoint-import-and-ui-integration-2026-10 \
  https://github.com/Throwfox/living-evidence.git \
  /srv/living-evidence/app
cd /srv/living-evidence/app
git rev-parse HEAD
sudo bash deploy/lightsail/install-app.sh
```

For a private repository, create a verified `git archive` locally, transfer it to the server, and extract it into `/srv/living-evidence/app`. Record the verified source identity before running the installer:

```bash
sudo install -d -o root -g root -m 0755 /srv/living-evidence/app
sudo tar -xzf /home/ubuntu/living-evidence-SHORT_COMMIT.tar.gz -C /srv/living-evidence/app
sudo tee /srv/living-evidence/app/.deployment-source >/dev/null <<'EOF'
DEPLOY_BRANCH=checkpoint-import-and-ui-integration-2026-10
DEPLOY_COMMIT=FULL_COMMIT_SHA
SOURCE_ARCHIVE_SHA256=ARCHIVE_SHA256
EOF
sudo chmod 0644 /srv/living-evidence/app/.deployment-source
sudo bash /srv/living-evidence/app/deploy/lightsail/install-app.sh
```

The installer creates a minimal `{}` configuration on the first installation. Add API credentials later with a root-only editor and preserve ownership `root:living-evidence` and mode `0640`.

## Install the checkpoint bundle

Copy this file to the server:

`glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip`

Place it at:

`/srv/living-evidence/checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip`

Verify the file before importing:

```bash
echo 'fc856534775df1f43a7509fed2dc327d1089c1cb33de0ec88d77ed7ce9b34d56  /srv/living-evidence/checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip' | sha256sum --check
sudo chown living-evidence:living-evidence /srv/living-evidence/checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip
sudo chmod 0640 /srv/living-evidence/checkpoint-bundles/glp1-cancer-normalization-haoran-20261018-bundle.lecp.zip
```

Use the Interface checkpoint page to inspect and import the bundle into a new store. The Interface reads and writes the server-side bundle directory above.

## Add the Caddy site

Generate a password hash inside the Caddy container. Enter the password at the prompt so it stays out of shell history:

```bash
read -rsp 'Living Evidence password: ' LE_PASSWORD; echo
LE_HASH="$(docker exec trialrecruit-caddy caddy hash-password --plaintext "${LE_PASSWORD}")"
unset LE_PASSWORD
printf '%s\n' "${LE_HASH}"
```

Copy `deploy/lightsail/Caddyfile.site.template` into the existing Caddyfile, replacing the username and hash placeholders. Validate and reload Caddy:

```bash
docker exec trialrecruit-caddy caddy validate --config /etc/caddy/Caddyfile
docker exec trialrecruit-caddy caddy reload --config /etc/caddy/Caddyfile
```

## Enable local daily backups

The timer creates daily archives of stores and bundles and retains 14 days:

```bash
sudo install -o root -g root -m 0750 deploy/lightsail/backup-living-evidence.sh /usr/local/sbin/backup-living-evidence
sudo install -o root -g root -m 0644 deploy/lightsail/living-evidence-backup.service /etc/systemd/system/
sudo install -o root -g root -m 0644 deploy/lightsail/living-evidence-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now living-evidence-backup.timer
sudo systemctl list-timers living-evidence-backup.timer
```

## Verification

```bash
systemctl is-active living-evidence.service
curl --fail --silent --show-error http://127.0.0.1:8010/ >/dev/null
sudo journalctl -u living-evidence.service -n 100 --no-pager
```

From a separate computer, verify that the public URL requests credentials and loads the Interface after authentication. Import the formal bundle into a new store and confirm the active `normalize/v1` checkpoint, 109 studies, 1,663 claims, 9 missing PICO-code cases, and 425 pending semantic-adjudication cases.

## Rollback

The application service can be stopped independently:

```bash
sudo systemctl disable --now living-evidence.service
```

Restore the backed-up Caddyfile and reload Caddy to remove the public route. Existing TrialRecruit containers and data remain in their existing directories and volumes.
