# Distributed rustfs benchmark

Measures what running rustfs on several pods costs, for issue #4. Three test servers run beside the live one in `boettiger-lab`, with no Ingress and none of the live labels:

- `rb-single`: 1 pod, single-drive mode, the layout we run today
- `rb-site`: 4 pods in one site (Fullerton), one per node
- `rb-spread`: 4 pods in 4 different zones

All three run rustfs 1.0.7 with the live env and resources and a 20Gi `rook-ceph-block` volume per pod. Parity is rustfs's default for 4 drives (not set).

Second round: `gen-deployments.py` writes `deployments.yaml`, the planned production layout (four Deployments `rd-0` … `rd-3` in `sdsu-rci`, one 250Gi drive each), benchmarked by `bench-rd-job.yaml` (`results-rd.txt`) and put through pod loss by `run-failover-rd.sh <drive> delete|move` (`failover-rd-*.txt`).

## Files

- `gen-servers.py` writes `servers.yaml` (StatefulSets and Services). The servers read their admin keys from Secret `rustfs-bench-credentials`, made by hand with random values (below).
- `bench-job.yaml` runs MinIO's `warp` against each server in turn, 30 s per test, from a client pod in Fullerton on a node with no server pod. Output: `results.txt`.
- `failover-job.yaml` and `run-failover.sh <server> <pod>` put a 300 s small-GET load on one server and delete one pod gracefully during it. Output: `failover-<server>.txt`.

## Run

```
kubectl create secret generic rustfs-bench-credentials -n boettiger-lab \
  --from-literal=RUSTFS_ACCESS_KEY=$(openssl rand -hex 12) \
  --from-literal=RUSTFS_SECRET_KEY=$(openssl rand -hex 24)
python3 bench/gen-servers.py
kubectl apply -f bench/servers.yaml
kubectl apply -f bench/bench-job.yaml
bash bench/run-failover.sh rb-site rb-site-1
```

## Clean up

```
kubectl delete job -n boettiger-lab rustfs-bench rustfs-failover-rb-single rustfs-failover-rb-site rustfs-failover-rb-spread
kubectl delete -f bench/servers.yaml
# the StatefulSets delete their PVCs (persistentVolumeClaimRetentionPolicy: Delete); check none remain:
kubectl get pvc -n boettiger-lab -l "app in (rb-single,rb-site,rb-spread)"
kubectl delete secret -n boettiger-lab rustfs-bench-credentials
```
