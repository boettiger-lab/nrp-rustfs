#!/usr/bin/env bash
# Usage: bench/run-failover.sh <server> <pod-to-delete>
# Starts the read load, waits until warp is measuring, deletes the pod gracefully
# (never --force), and prints when it was deleted and when the replacement was Ready.
set -euo pipefail
cd "$(dirname "$0")"
target=$1 victim=$2 ns=boettiger-lab job="rustfs-failover-$target"
sed -e "s/TARGET/$target/g" -e "s/ZONE/${ZONE:-fullerton}/g" failover-job.yaml | kubectl apply -f -
kubectl wait --for=condition=Ready pod -l job-name="$job" -n $ns --timeout=180s
# warp prints nothing until it finishes, so time the delete from the pod's start:
# preparing 1000 objects took ~150 s on rb-site; delete ~60 s into the 300 s read phase.
kubectl wait --for=condition=complete "job/$job" -n $ns --timeout=210s >/dev/null 2>&1 || true
echo "delete $victim at $(date -u +%H:%M:%S)"
kubectl delete pod "$victim" -n $ns --wait=false
kubectl wait --for=delete pod/"$victim" -n $ns --timeout=120s >/dev/null 2>&1 || true
kubectl wait --for=condition=Ready pod/"$victim" -n $ns --timeout=600s
echo "$victim Ready again at $(date -u +%H:%M:%S)"
kubectl wait --for=condition=complete "job/$job" -n $ns --timeout=600s
kubectl logs -n $ns "job/$job" -c bench
