#!/bin/sh
# certbot deploy hook: runs only after a certificate was actually renewed.
# Install: cp to /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh && chmod 755
# (or add "deploy_hook = ..." under [renewalparams] in /etc/letsencrypt/renewal/<domain>.conf)
set -eu
if nginx -t; then
  systemctl reload nginx
  echo "nginx reloaded for: ${RENEWED_DOMAINS:-unknown}"
else
  echo "nginx -t failed, not reloading" >&2
  exit 1
fi
