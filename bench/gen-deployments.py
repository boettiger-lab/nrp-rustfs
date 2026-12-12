#!/usr/bin/env python3
"""Write bench/deployments.yaml: a 4-drive rustfs as four Deployments, for nrp-rustfs#4.

NRP's docs say a long-running pod must be a Deployment, and that a StatefulSet pod on
an unreachable node is never replaced. So each drive is its own Deployment (rd-0 ...
rd-3: 1 replica, Recreate, its own PVC) with its own headless Service, which gives it
the fixed address rustfs's drive list needs. A shared label keeps them on different
nodes. Service `rd` is the client entry point. Zone sdsu-rci, 250Gi per drive, as
planned for production. Nothing here touches the live rustfs.
"""
import json

IMAGE = "rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c"
NS, ZONE, N, SIZE = "boettiger-lab", "sdsu-rci", 4, "250Gi"
PART = {"app.kubernetes.io/part-of": "rustfs-bench"}
GROUP = {"app": "rd"}
VOLUMES = f"http://rd-{{0...{N-1}}}.{NS}.svc.cluster.local:9000/data"

def drive(i):
    name = f"rd-{i}"
    me = {"rustfs-drive": name}
    labels = {**PART, **GROUP, **me}
    env = [
        {"name": "RUSTFS_VOLUMES", "value": VOLUMES},
        {"name": "RUSTFS_LOCAL_ENDPOINT_HOST", "value": f"{name}.{NS}.svc.cluster.local"},
        {"name": "RUSTFS_ADDRESS", "value": ":9000"},
        {"name": "RUSTFS_CONSOLE_ENABLE", "value": "false"},
        {"name": "RUSTFS_REGION", "value": "us-east-1"},
        {"name": "RUSTFS_SERVER_DOMAINS", "value": f"rd.{NS}.svc.cluster.local,rd"},
        {"name": "RUSTFS_OBJECT_CACHE_ENABLE", "value": "true"},
        {"name": "RUSTFS_OBJECT_CACHE_TTL_SECS", "value": "300"},
        {"name": "RUSTFS_ACCESS_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-bench-credentials", "key": "RUSTFS_ACCESS_KEY"}}},
        {"name": "RUSTFS_SECRET_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-bench-credentials", "key": "RUSTFS_SECRET_KEY"}}},
    ]
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim",
           "metadata": {"name": f"{name}-data", "namespace": NS, "labels": {**PART, **GROUP}},
           "spec": {"storageClassName": "rook-ceph-block", "accessModes": ["ReadWriteOnce"],
                    "resources": {"requests": {"storage": SIZE}}}}
    # Headless, and listed before Ready: the drives must find each other to form the set.
    svc = {"apiVersion": "v1", "kind": "Service",
           "metadata": {"name": name, "namespace": NS, "labels": PART},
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
                        "nodeAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": [
                            {"key": "topology.kubernetes.io/zone", "operator": "In", "values": [ZONE]},
                            {"key": "feature.node.kubernetes.io/pci-10de.present", "operator": "NotIn", "values": ["true"]}]}]}},
                        "podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
                            {"labelSelector": {"matchLabels": GROUP}, "topologyKey": "kubernetes.io/hostname"}]},
                    },
                    "securityContext": {"runAsUser": 10001, "runAsGroup": 10001, "fsGroup": 10001},
                    "initContainers": [{
                        "name": "fix-permissions", "image": "busybox:1.36",
                        "command": ["sh", "-c", "chown -R 10001:10001 /data"],
                        "securityContext": {"runAsUser": 0},
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}],
                        "resources": {"requests": {"cpu": "100m", "memory": "64Mi"}, "limits": {"cpu": "100m", "memory": "64Mi"}},
                    }],
                    "containers": [{
                        "name": "rustfs", "image": IMAGE, "imagePullPolicy": "IfNotPresent",
                        "ports": [{"name": "s3", "containerPort": 9000}],
                        "env": env,
                        "volumeMounts": [{"name": "data", "mountPath": "/data"}],
                        "resources": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"cpu": "2", "memory": "4Gi"}},
                        "readinessProbe": {"httpGet": {"path": "/health/ready", "port": 9000}, "initialDelaySeconds": 10, "periodSeconds": 5},
                        "livenessProbe": {"httpGet": {"path": "/health", "port": 9000}, "initialDelaySeconds": 60, "periodSeconds": 10, "failureThreshold": 6},
                    }],
                    "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": f"{name}-data"}}],
                },
            },
        },
    }
    return [pvc, svc, dep]

docs = [d for i in range(N) for d in drive(i)]
docs.append({"apiVersion": "v1", "kind": "Service",
             "metadata": {"name": "rd", "namespace": NS, "labels": PART},
             "spec": {"selector": GROUP, "ports": [{"name": "s3", "port": 80, "targetPort": 9000}]}})
with open("bench/deployments.yaml", "w") as f:
    f.write("# Generated by bench/gen-deployments.py. Edit that, not this.\n")
    for d in docs:
        f.write("---\n" + json.dumps(d, indent=1) + "\n")
print("wrote bench/deployments.yaml:", len(docs), "documents")
