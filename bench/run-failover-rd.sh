#!/usr/bin/env bash
# Usage: bench/run-failover-rd.sh <drive> delete|move
# Pod loss on the four-Deployment server (bench/deployments.yaml), under the same
# 300 s small-GET load as run-failover.sh:
#   delete  graceful delete of the drive's pod; Recreate starts a new one, maybe on the same node
#   move    exclude the pod's node from the Deployment's affinity, so the new pod must run on
#           another node and its volume must move: the closest we can get to losing a node
# Prints when the old pod went, when a new pod was Ready, and where; then the warp log.
set -euo pipefail
cd "$(dirname "$0")"
drive=$1 mode=$2 ns=boettiger-lab job=rustfs-failover-rd
sed -e "s/TARGET/rd/g" -e "s/ZONE/sdsu-rci/g" -e "/pci-10de/d" -e "s/cpu: \"4\"/cpu: \"2\"/g" failover-job.yaml | kubectl apply -f -
kubectl wait --for=jsonpath="{.status.active}"=1 job/$job -n $ns --timeout=60s >/dev/null
kubectl wait --for=condition=Ready pod -l job-name=$job -n $ns --timeout=300s
# warp prints nothing until it ends; give it time to upload its objects and start reading.
kubectl wait --for=condition=complete job/$job -n $ns --timeout=210s >/dev/null 2>&1 || true
old=$(kubectl get pod -n $ns -l rustfs-drive=$drive -o jsonpath='{.items[0].metadata.name} {.items[0].spec.nodeName}')
echo "old pod/node: $old"
set -- $old; pod=$1 node=$2
echo "$mode at $(date -u +%H:%M:%S)"
if [ "$mode" = move ]; then
  kubectl patch deploy $drive -n $ns --type=json -p "[{\"op\":\"add\",\"path\":\"/spec/template/spec/affinity/nodeAffinity/requiredDuringSchedulingIgnoredDuringExecution/nodeSelectorTerms/0/matchExpressions/-\",\"value\":{\"key\":\"kubernetes.io/hostname\",\"operator\":\"NotIn\",\"values\":[\"$node\"]}}]"
else
  kubectl delete pod $pod -n $ns --wait=false
fi
kubectl wait --for=delete pod/$pod -n $ns --timeout=300s >/dev/null 2>&1 || true
echo "old pod gone at $(date -u +%H:%M:%S)"
kubectl rollout status deploy/$drive -n $ns --timeout=600s >/dev/null
echo "new pod Ready at $(date -u +%H:%M:%S): $(kubectl get pod -n $ns -l rustfs-drive=$drive -o jsonpath='{.items[0].metadata.name} {.items[0].spec.nodeName}')"
kubectl wait --for=condition=complete job/$job -n $ns --timeout=600s
kubectl logs -n $ns job/$job -c bench
kubectl delete job $job -n $ns >/dev/null
