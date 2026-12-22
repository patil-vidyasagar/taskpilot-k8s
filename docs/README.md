# TaskPilot — Kubernetes DevOps Demo Platform

A reproducible 3-tier application (Flask API + Postgres + nginx frontend) running on a **kind** Kubernetes cluster inside a Rocky Linux VM — provisioned end-to-end by one Ansible playbook. Everything is demoable live in the browser through a 1-second-polling dashboard that reads real cluster state via the Kubernetes API.

![Baseline](docs/screenshots/01-baseline.png)

## 📹 Demo video

Watch the full walkthrough: persistence, self-healing, HPA autoscaling, canary 10% → 20%, rolling update, rollback.

**https://github.com/patil-vidyasagar/taskpilot-k8s/releases/tag/v1.0**

## What this demonstrates

| Feature | How to see it | Kubernetes primitive |
|---|---|---|
| Persistent tasks | Add a task, kill the pod, tasks remain | PVC + Deployment + Service |
| Load balancing | Add 3 tasks — served by two different pods | `replicas: 2` behind Service |
| Self-healing | Kill One Pod → recovers in ~5s | ReplicaSet |
| Autoscaling | Start Traffic Spike → 2→5 pods → 2 on stop | HPA (50% CPU, metrics-server) |
| **Canary 10% → 20%** | Start Canary → traffic split via ingress weight | nginx ingress canary annotations |
| Zero-downtime rollout | Promote canary → main rolls v6→v7, 0 health errors | RollingUpdate `maxSurge:1 maxUnavailable:0` |
| Rollback | Rollback to v6 | `kubectl set image` via API |
| High availability | Eviction blocked below 2 pods | PodDisruptionBudget `minAvailable:2` |
| Least-privilege RBAC | API SA can only read pods/metrics/HPA, patch deployments/ingresses | ServiceAccount + Role |
| Zero-trust networking | untrusted pod → API/DB blocked | NetworkPolicy default-deny + 5 allows |
| Secrets | DB creds in `taskpilot-db` Secret via `secretKeyRef` | Secret |
| One-command rebuild | `ansible-playbook ansible/deploy-all.yml` | Ansible |

## Architecture

```
Browser ──► ingress-nginx (port 80)
              ├── /        ──► landing-page (nginx serves index.html)
              └── /api/*   ──► api (2–5 pods, v6 stable)
                                  │   └─► api-canary (1 pod v7, canary-weight 10%/20%)
                                  └──► postgres (PVC)
                                  └──► Kubernetes API (metrics-server, HPA status)
```

Full Mermaid diagram in [`docs/architecture.md`](docs/architecture.md).

## Repo layout

```
.
├── Vagrantfile                  # Rocky 9 VM + auto-provision (Docker, kubectl, kind, helm, ansible)
├── ansible/deploy-all.yml       # one-command rebuild playbook (idempotent)
├── taskpilot/
│   ├── api/                     # Flask API: tasks + metrics + burn + deploy + canary
│   ├── frontend/index.html      # single-file live dashboard (no build step)
│   └── k8s/                     # 9 manifests: secret, rbac, postgres, api, frontend, ingress, hpa, pdb, netpol
└── docs/
    ├── architecture.md
    ├── what-id-do-at-10x.md
    └── screenshots/
```

## Quickstart (from a clean VM)

```bash
# 1. Boot VM — installs Docker, kubectl, kind, helm, ansible, opens firewall ports
vagrant up

# 2. Upload the source bundle
vagrant upload taskpilot-bundle.tar.gz /home/vagrant/

# 3. One command rebuilds everything: cluster → images → ingress → metrics → app → HPA → PDB → RBAC → netpol
vagrant ssh -c "tar -xzf /home/vagrant/taskpilot-bundle.tar.gz -C /home/vagrant && \
               ansible-playbook /home/vagrant/ansible/deploy-all.yml"
```

Then open **http://localhost** — TaskPilot dashboard.

The playbook is idempotent — re-running it skips steps that are already done.

## Demo scenarios

### 1. Persistence + load balancing

Add `Buy milk` and `Ship report` — each task shows the pod that served it. Two pods, one database.

![Load balancing](docs/screenshots/02-tasks-loadbalancing.png)

### 2. Self-healing

Click **💥 Kill One Pod** → pod disappears → new pod in ~5s → tasks intact.

![Self-healing](docs/screenshots/03-self-healing.png)

### 3. Autoscaling (HPA)

Click **🔥 Start Traffic Spike** → 4 workers send 1s CPU bursts → HPA scales 2→5 on 50% CPU target → **⏹ Stop Traffic** → scale-down after 60s stabilization window.

![HPA scale-up](docs/screenshots/04-hpa-scaleup.png)

### 4. Canary 10% → 20%

Click **🕊️ Start Canary v7 (10%)** → 1× v7 pod + canary ingress added → ~10% of `/api` traffic goes to v7 → **📈 Bump to 20%** → promote button unlocks after 15s soak with 0 errors → **✅ Promote v7** rolls main deployment to v7 and removes canary.

![Canary 10%](docs/screenshots/06-canary-10.png)

![Canary 20%](docs/screenshots/07-canary-20.png)

### 5. Rolling update

Promote canary (or click **🚀 Deploy v7 (rolling)**) → pods roll one at a time with `maxSurge:1 maxUnavailable:0` → hundreds of health checks, 0 errors.

![Rolling update](docs/screenshots/08-rolling-promote.png)

![Rolling complete](docs/screenshots/09-rolling-complete.png)

### 6. Rollback

Click **↩️ Rollback to v6** → same rolling machinery in reverse.

![Rollback](docs/screenshots/10-rollback.png)

### 7. Security proofs (terminal)

```bash
kubectl get pods -A                # all Running
kubectl get hpa                    # x%/50%, 2 replicas
kubectl get pdb                    # ALLOWED DISRUPTIONS 0
kubectl get netpol -n default      # 5 policies

# untrusted pod cannot reach API or DB:
kubectl run nettest --image=busybox:1.36 --restart=Never --command -- sleep 3600
kubectl exec nettest -- sh -c 'wget -qO- --timeout=2 http://api/api/health && echo ALLOWED || echo BLOCKED'
kubectl exec nettest -- sh -c 'nc -z -w 2 postgres 5432 && echo ALLOWED || echo BLOCKED'
# both print BLOCKED
```

![NetPol blocked](docs/screenshots/13-netpol-blocked.png)

### 8. Secrets wiring

DB credentials live in a Kubernetes Secret, mounted via `secretKeyRef` on both Postgres and API pods.

![Secret wiring](docs/screenshots/14-secret.png)

### 9. One-command rebuild

From a clean VM, `ansible-playbook ansible/deploy-all.yml` creates the whole platform.

![Ansible playbook](docs/screenshots/15-ansible-playbook.png)

## Known constraints

- **5 GB VM** — pod cgroup limits are tight (api 400m CPU). HPA scale-up can take 20–40s because metrics-server resolution is 15s and HPA runs its own cycle.
- **kind** — single node. A 3-node variant was abandoned due to host RAM pressure.
- **metrics-server** uses `--metric-resolution=15s` — the minimum allowed above kubelet-request-timeout (10s). Values like 2s or 10s panic on start. The UI's 1s event log is JS state-diffing; CPU numbers refresh every ~15s.
- **Grafana/Prometheus not included** — the API reads metrics-server directly. Grafana would add ~250 MB RAM on top of the 5 GB VM.

## What I'd do at 10× scale

- EKS + IRSA + ECR + RDS instead of kind + Docker + local Postgres
- ArgoCD pull-based GitOps instead of API-triggered patches
- Argo Rollouts for canary with automated analysis (replace manual soak gate)
- Prometheus + Grafana + alerting; OpenTelemetry tracing
- Terraform for cluster; Ansible retained for host bootstrap
- GitHub Actions CI → GHCR → ArgoCD auto-deploy on push
- Multi-namespace tenants with ResourceQuota + LimitRange

Full detail in [`docs/what-id-do-at-10x.md`](docs/what-id-do-at-10x.md).

## Tech stack

Rocky Linux 9 · VirtualBox + Vagrant · Docker · kind · kubectl · Helm · Ansible · Python 3.11 / Flask · PostgreSQL 15 · nginx · metrics-server · Kubernetes 1.31 (HPA v2, PodDisruptionBudget, NetworkPolicy, RBAC, Secret, PVC, Ingress canary, RollingUpdate)