#!/usr/bin/env python3
"""Write bench/servers.yaml: three throwaway rustfs servers for nrp-rustfs#4.

  rb-single  1 pod, 1 volume: the live layout, on the new release
  rb-site    4 pods, one per node, all in one site
  rb-spread  4 pods, each in a different site of us-west

All run rustfs 1.0.7 with the live pod's env and resources, so the only
differences are the layout and the placement. Nothing here touches the live
rustfs: different names, labels (not k8s-app: rustfs), Secret and volumes.
"""
import json

IMAGE = "rustfs/rustfs:1.0.7@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c"
NS = "boettiger-lab"
SITE = "fullerton"   # the client and the one-site servers run here
LABELS = {"app.kubernetes.io/part-of": "rustfs-bench"}

def node_affinity(site=None):
    exprs = [
        {"key": "topology.kubernetes.io/region", "operator": "In", "values": ["us-west"]},
        {"key": "feature.node.kubernetes.io/pci-10de.present", "operator": "NotIn", "values": ["true"]},
    ]
    if site:
        exprs.append({"key": "topology.kubernetes.io/zone", "operator": "In", "values": [site]})
    return {"requiredDuringSchedulingIgnoredDuringExecution": {"nodeSelectorTerms": [{"matchExpressions": exprs}]}}

def server(name, replicas, site, spread_key):
    hl = f"{name}-hl"
    fqdn = f"{hl}.{NS}.svc.cluster.local"
    env = [
        {"name": "RUSTFS_ADDRESS", "value": ":9000"},
        {"name": "RUSTFS_CONSOLE_ENABLE", "value": "false"},
        {"name": "RUSTFS_REGION", "value": "us-east-1"},
        {"name": "RUSTFS_SERVER_DOMAINS", "value": f"{name}.{NS}.svc.cluster.local,{name}"},
        {"name": "RUSTFS_OBJECT_CACHE_ENABLE", "value": "true"},
        {"name": "RUSTFS_OBJECT_CACHE_TTL_SECS", "value": "300"},
        {"name": "RUSTFS_ACCESS_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-bench-credentials", "key": "RUSTFS_ACCESS_KEY"}}},
        {"name": "RUSTFS_SECRET_KEY", "valueFrom": {"secretKeyRef": {"name": "rustfs-bench-credentials", "key": "RUSTFS_SECRET_KEY"}}},
    ]
    if replicas == 1:
        env.append({"name": "RUSTFS_VOLUMES", "value": "/data"})
    else:
        env += [
            {"name": "RUSTFS_VOLUMES", "value": f"http://{name}-{{0...{replicas-1}}}.{fqdn}:9000/data"},
            {"name": "POD_NAME", "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}},
            {"name": "RUSTFS_LOCAL_ENDPOINT_HOST", "value": f"$(POD_NAME).{fqdn}"},
        ]
    sel = {"app": name}
    affinity = {"nodeAffinity": node_affinity(site)}
    if spread_key:
        affinity["podAntiAffinity"] = {"requiredDuringSchedulingIgnoredDuringExecution": [
            {"labelSelector": {"matchLabels": sel}, "topologyKey": spread_key}]}
    sts = {
        "apiVersion": "apps/v1", "kind": "StatefulSet",
        "metadata": {"name": name, "namespace": NS, "labels": {**LABELS, **sel}},
        "spec": {
            "replicas": replicas, "serviceName": hl, "podManagementPolicy": "Parallel",
            "selector": {"matchLabels": sel},
            "persistentVolumeClaimRetentionPolicy": {"whenDeleted": "Delete", "whenScaled": "Delete"},
            "template": {
                "metadata": {"labels": {**LABELS, **sel}},
                "spec": {
                    "affinity": affinity,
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
                        # The live pod's requests and limits.
                        "resources": {"requests": {"cpu": "1", "memory": "2Gi"}, "limits": {"cpu": "2", "memory": "4Gi"}},
                        "readinessProbe": {"httpGet": {"path": "/health/ready", "port": 9000}, "initialDelaySeconds": 10, "periodSeconds": 5},
                        "livenessProbe": {"httpGet": {"path": "/health", "port": 9000}, "initialDelaySeconds": 60, "periodSeconds": 10, "failureThreshold": 6},
                    }],
                },
            },
            "volumeClaimTemplates": [{
                "metadata": {"name": "data"},
                "spec": {"storageClassName": "rook-ceph-block", "accessModes": ["ReadWriteOnce"],
                         "resources": {"requests": {"storage": "20Gi"}}},
            }],
        },
    }
    # Headless: lets the pods find each other before they are Ready.
    headless = {"apiVersion": "v1", "kind": "Service",
                "metadata": {"name": hl, "namespace": NS, "labels": LABELS},
                "spec": {"clusterIP": "None", "publishNotReadyAddresses": True, "selector": sel,
                         "ports": [{"name": "s3", "port": 9000}]}}
    svc = {"apiVersion": "v1", "kind": "Service",
           "metadata": {"name": name, "namespace": NS, "labels": LABELS},
           "spec": {"selector": sel, "ports": [{"name": "s3", "port": 80, "targetPort": 9000}]}}
    return [headless, svc, sts]

docs = (server("rb-single", 1, SITE, None)
        + server("rb-site", 4, SITE, "kubernetes.io/hostname")
        + server("rb-spread", 4, None, "topology.kubernetes.io/zone"))
with open("bench/servers.yaml", "w") as f:
    f.write("# Generated by bench/gen-servers.py. Edit that, not this.\n")
    for d in docs:
        f.write("---\n" + json.dumps(d, indent=1) + "\n")
print("wrote bench/servers.yaml:", len(docs), "documents")
