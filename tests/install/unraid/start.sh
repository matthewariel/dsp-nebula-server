#!/bin/sh
# Starts what the pretend Unraid needs. The registry answers under the names of the real ones, so a form can keep its image name
# and still nothing leaves this box. Docker talks plain HTTP to them, because they are named as insecure.
set -eu
insecure=
for name in ${REGISTRIES:-ghcr.io}; do
  echo "127.0.0.1 $name" >> /etc/hosts
  insecure="$insecure --insecure-registry $name"
done
mkdir -p /pretend/registry
REGISTRY_HTTP_ADDR=127.0.0.1:80 REGISTRY_STORAGE_FILESYSTEM_ROOTDIRECTORY=/pretend/registry REGISTRY_LOG_LEVEL=error registry serve /etc/docker/registry/config.yml > /pretend/registry.log 2>&1 &
python3 /opt/pretend/messages.py &
# shellcheck disable=SC2086
exec dockerd-entrypoint.sh dockerd --host=unix:///var/run/docker.sock $insecure
