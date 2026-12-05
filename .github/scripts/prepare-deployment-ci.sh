#!/usr/bin/env bash
set -euo pipefail

create_cluster() {
  kind create cluster --name a13n-local \
    --image kindest/node:v1.34.0@sha256:7416a61b42b1662ca6ca89f02028ac133a309a2a30ba309614e8ec94d976dc5a \
    --config deploy/kubernetes/kind-local.yaml --wait 5m &&
    kubectl --context kind-a13n-local wait --for=condition=Ready nodes --all --timeout=60s
}

stage_image() {
  local image=$1 tag=$2 archive=$3
  if [[ -n "$image" ]]; then
    docker pull --platform linux/amd64 "$image" && docker tag "$image" "$tag"
  else
    zstd -dc "$archive" | docker load
  fi
}

stage_images() {
  stage_image "$SANDBOX_DIGEST" a13n-sandbox:ci "$RUNNER_TEMP/ci-sandbox/sandbox.tar.zst" || return
  if [[ "$mode" == helm ]]; then
    stage_image "$SERVICE_DIGEST" a13n-service:ci "$RUNNER_TEMP/service-image/checkout-image.tar.zst" || return
    stage_image "$BROWSER_DIGEST" a13n-browser:ci "$RUNNER_TEMP/browser-image/checkout-image.tar.zst"
  fi
}

mode=$1
case "$mode" in helm | journeys) ;; *) exit 2 ;; esac
create_cluster & cluster_pid=$!
stage_images & images_pid=$!
make sync & sync_pid=$!

# Join every task before diagnostics or cleanup runs, including when one fails.
status=0
for pid in "$cluster_pid" "$images_pid" "$sync_pid"; do
  wait "$pid" || status=$?
done
exit "$status"
