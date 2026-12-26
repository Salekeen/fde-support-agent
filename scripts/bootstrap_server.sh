#!/usr/bin/env bash
# From nothing to a server that CI can deploy to. Run once, from the repository root.
#   needs: Docker, AWS credentials in ~/.aws/credentials, a Gemini key in .env
# 1. creates an SSH deploy key           (~/.ssh/fde_deploy, if missing)
# 2. creates the server with Terraform   (infra/main.tf)
# 3. generates the production secrets    (.env.production, git-ignored, if missing)
# 4. waits for the server's first boot and copies the secrets file to it
# After this, CI deploys on every push to main. Terraform state stays in infra/ on this machine;
# moving it to a locked S3 backend is the next step once more than one person deploys.
set -euo pipefail
cd "$(dirname "$0")/.."
KEY="$HOME/.ssh/fde_deploy"
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N "" -C "fde-support-agent-deploy" -f "$KEY"

tf() { docker run --rm -v "$HOME/.aws:/root/.aws:ro" -v "$PWD/infra:/w" -w /w hashicorp/terraform:1.9 "$@"; }
tf init -input=false >/dev/null
tf apply -auto-approve -input=false -var "ssh_public_key=$(cat "$KEY.pub")"
HOST=$(tf output -raw public_ip)
NAME=$(tf output -raw hostname)

if [ ! -f .env.production ]; then
  GEMINI=$(grep '^GEMINI_API_KEY=' .env | cut -d= -f2- | tr -d ' "\r')
  [ -n "$GEMINI" ] || { echo "Put GEMINI_API_KEY in .env first" >&2; exit 1; }
  r() { openssl rand -hex 12; }
  ( umask 077; cat > .env.production <<ENV
GEMINI_API_KEY=$GEMINI
LLM_MODELS=gemini-3.5-flash-lite,gemini-3.1-flash-lite
ADMIN_TOKEN=adm-$(r)
TENANT_TOKENS=aurora=aur-$(r),bytekart=byt-$(r),greenleaf=grn-$(r)
POSTGRES_PASSWORD=$(r)
SITE_ADDRESS=$NAME
ENV
  )
fi

echo "Waiting for the server's first boot..."
for _ in $(seq 1 40); do
  if ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=8 "ec2-user@$HOST" 'test -f /opt/agent/.ready && docker compose version' >/dev/null 2>&1; then break; fi
  sleep 8
done
scp -q -i "$KEY" .env.production "ec2-user@$HOST:/opt/agent/.env"
ssh -i "$KEY" "ec2-user@$HOST" 'chmod 600 /opt/agent/.env'

cat <<DONE

Server ready: https://$NAME
Set these GitHub repository secrets, then push to main:
  gh secret set DEPLOY_HOST --body "$HOST"
  gh secret set DEPLOY_SSH_KEY < "$KEY"
  gh secret set GEMINI_API_KEY          (paste the key when asked)
To remove everything:  docker run --rm -v ~/.aws:/root/.aws:ro -v "\$PWD/infra:/w" -w /w hashicorp/terraform:1.9 destroy -var ssh_public_key=x
DONE
