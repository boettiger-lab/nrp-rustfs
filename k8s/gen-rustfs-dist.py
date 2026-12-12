#!/usr/bin/env python3
"""Write k8s/rustfs-dist.yaml: rustfs as four drives, one Deployment each (#4).

Each drive rustfs-N is a Deployment (1 replica, Recreate) with its own 250Gi PVC
rustfs-N-data and its own headless Service rustfs-N, which gives the drive the fixed
address RUSTFS_VOLUMES lists. Not a StatefulSet: NRP requires long-running pods to be
Deployments, and a StatefulSet pod on an unreachable node is never replaced (#4).

Placement: zone sdsu-rci (owner, 2026-12-12), one drive per node, GPU nodes only
when no CPU node has room. A PodDisruptionBudget lets one drive go at a time.

Pods carry k8s-app: rustfs, which both NetworkPolicies select, and
app.kubernetes.io/name: rustfs-dist. Until cutover the Services rustfs-s3 and
rustfs-console select the old pod by app.kubernetes.io/name: rustfs-single; the
temporary Service rustfs-dist reaches the new drives. Measured on a test copy of
this layout: one 4-drive set, EC parity 2, ~500 GiB usable (#4).

    python3 k8s/gen-rustfs-dist.py && kubectl apply -f k8s/rustfs-dist.yaml
"""
import json

IMAGE = "rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c"
NS, ZONE, N, SIZE = "boettiger-lab", "sdsu-rci", 4, "250Gi"
GROUP = {"app.kubernetes.io/name": "rustfs-dist"}
VOLUMES = f"http://rustfs-{{0...{N-1}}}.{NS}.svc.cluster.local:9000/data"
# The live Deployment's domains, plus the temporary Service used before cutover.
DOMAINS = ",".join([
    "rustfs.nrp-nautilus.io",
    "rustfs-s3.boettiger-lab.svc.cluster.local", "rustfs-s3.boettiger-lab.svc", "rustfs-s3.boettiger-lab", "rustfs-s3",
    "rustfs-dist.boettiger-lab.svc.cluster.local", "rustfs-dist.boettiger-lab.svc", "rustfs-dist.boettiger-lab", "rustfs-dist",
])

def drive(i):
    name = f"rustfs-{i}"
    me = {"rustfs-drive": name}
    labels = {"k8s-app": "rustfs", **GROUP, **me}
    env = [
        {"name": "RUSTFS_VOLUMES", "value": VOLUMES},
        {"name": "RUSTFS_LOCAL_ENDPOINT_HOST", "value": f"{name}.{NS}.svc.cluster.local"},
        {"name": "RUSTFS_ADDRESS", "value": ":9000"},
        {"name": "RUSTFS_CONSOLE_ADDRESS", "value": ":9001"},
        {"name": "RUSTFS_CONSOLE_ENABLE", "value": "true"},
        {"name": "RUSTFS_REGION", "value": "us-east-1"},
        {"name": "RUSTFS_SERVER_DOMAINS", "value": DOMAINS},
        {"name": "RUSTFS_CORS_ALLOWED_ORIGINS", "value": "*"},
        {"name": "RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS", "value": "*"},
        {"name": "RUSTFS_OBJECT_CACHE_ENABLE", "value": "true"},
        {"name": "RUSTFS_OBJECT_CACHE_TTL_SECS", "value": "300"},
        {"name": "RUSTFS_ACCESS_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-credentials", "key": "RUSTFS_ACCESS_KEY"}}},
        {"name": "RUSTFS_SECRET_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-credentials", "key": "RUSTFS_SECRET_KEY"}}},
    ]
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim",
           "metadata": {"name": f"{name}-data", "namespace": NS, "labels": {**GROUP, **me}},
           "spec": {"storageClassName": "rook-ceph-block", "accessModes": ["ReadWriteOnce"],
                    "resources": {"requests": {"storage": SIZE}}}}
    # Headless and listed before Ready: the drives must reach each other to form the set.
    svc = {"apiVersion": "v1", "kind": "Service",
           "metadata": {"name": name, "namespace": NS, "labels": GROUP},
           "spec": {"clusterIP": "None", "publishNotReadyAddresses": True, "selector": me,
                    "ports": [{"name": "s3", "port": 9000}]}}
    dep = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": name, "namespace": NS, "labels": labels},
        "spec": {
            "replicas": 1, "strategy": {"type": "Recreate"},
            "selector": {"matchLabels": me},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "affinity": {
                        "nodeAffinity": {
                            "requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": [
                                {"key": "topology.kubernetes.io/zone", "operator": "In", "values": [ZONE]}]}]},
                            # Small CPU pods may use a GPU node, but prefer not to (nrp-kubernetes skill).
                            "preferredDuringSchedulingIgnoredDuringExecution": [{"weight": 100, "preference": {"matchExpressions": [
                                {"key": "feature.node.kubernetes.io/pci-10de.present", "operator": "NotIn", "values": ["true"]}]}}],
                        },
                        "podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
                            {"labelSelector": {"matchLabels": GROUP}, "topologyKey": "kubernetes.io/hostname"}]},
                    },
                    "securityContext": {"runAsUser": 10001, "runAsGroup": 10001, "fsGroup": 10001},
                    "initContainers": [{
                        "name": "fix-permissions", "image": "busybox:1.36",
                        "command": ["sh", "-c", "chown -R 10001:10001 /data /logs"],
                        "securityContext": {"runAsUser": 0},
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}, {"name": "logs", "mountPath": "/logs"}],
                        "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}, "limits": {"cpu": "100m", "memory": "64Mi"}},
                    }],
                    "containers": [{
                        "name": "rustfs", "image": IMAGE, "imagePullPolicy": "IfNotPresent",
                        "ports": [{"name": "s3", "containerPort": 9000}, {"name": "console", "containerPort": 9001}],
                        "env": env,
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}, {"name": "logs", "mountPath": "/logs"}],
                        "resources": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"cpu": "2", "memory": "4Gi"}},
                        "livenessProbe": {"httpGet": {"path": "/health", "port": 9000}, "initialDelaySeconds": 15, "periodSeconds": 30, "failureThreshold": 3},
                        "readinessProbe": {"httpGet": {"path": "/health/ready", "port": 9000}, "initialDelaySeconds": 10, "periodSeconds": 10, "failureThreshold": 3},
                    }],
                    "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": f"{name}-data"}},
                                {"name": "logs", "emptyDir": {}}],
                },
            },
        },
    }
    return [pvc, svc, dep]

docs = [d for i in range(N) for d in drive(i)]
docs.append({"apiVersion": "policy/v1", "kind": "PodDisruptionBudget",
             "metadata": {"name": "rustfs-dist", "namespace": NS},
             "spec": {"maxUnavailable": 1, "selector": {"matchLabels": GROUP}}})
# Temporary: the way in before cutover. Deleted once rustfs-s3 selects these pods.
docs.append({"apiVersion": "v1", "kind": "Service",
             "metadata": {"name": "rustfs-dist", "namespace": NS, "labels": GROUP},
             "spec": {"selector": GROUP, "ports": [{"name": "s3", "port": 80, "targetPort": 9000},
                                                   {"name": "console", "port": 81, "targetPort": 9001}]}})
with open("k8s/rustfs-dist.yaml", "w") as f:
    f.write("# Generated by k8s/gen-rustfs-dist.py. Edit that, not this.\n")
    for d in docs:
        f.write("---\n" + json.dumps(d, indent=1) + "\n")
print("wrote k8s/rustfs-dist.yaml:", len(docs), "documents")
