# Architecture

## Request flow

```mermaid
flowchart LR
    B[Browser<br/>localhost:80] --> I[ingress-nginx<br/>host port 80]
    I -->|path /| L[landing-page<br/>nginx · 1 pod]
    I -->|path /api · weight 90-100%| A[api<br/>Flask · 2-5 pods · v6]
    I -.->|path /api · canary 10-20%| C[api-canary<br/>Flask · 1 pod · v7]
    A --> DB[(postgres<br/>PVC 1Gi)]
    C --> DB
    A --> K[Kubernetes API<br/>metrics-server · HPA · deploy patch]
    H[hpa taskpilot-api<br/>50% CPU, 2-5 replicas] --> A
    P[pdb api-pdb<br/>minAvailable 2] -.-> A
    N[netpol default-deny<br/>+5 allow rules] -.-> A
    N -.-> C
    N -.-> DB
```

## Deploy path (fresh VM)

```mermaid
flowchart TB
    V1[vagrant up] --> VM[Rocky 9 VM<br/>Docker · kubectl · kind · helm · ansible]
    VM --> P1[ansible-playbook deploy-all.yml]
    P1 --> K1[kind create cluster devops]
    K1 --> IMG[docker build v6 + v7<br/>load into kind node]
    IMG --> ING[helm ingress-nginx]
    ING --> MS[metrics-server v0.7.2]
    MS --> MAN[kubectl apply k8s/*]
    MAN --> DONE[ready at http://localhost]
```

## Manifest map

| File | Resource | Purpose |
|---|---|---|
| `secret.yaml` | Secret `taskpilot-db` | DB creds via `secretKeyRef` |
| `rbac.yaml` | SA + Role + RoleBinding | API can read pods/metrics/HPA, patch deployments/ingresses, create/delete canary resources |
| `postgres.yaml` | PVC + Deployment + Service | Database, 1Gi persistent volume |
| `api.yaml` | Deployment + Service | Flask API, `replicas: 2`, RollingUpdate `maxSurge:1 maxUnavailable:0`, image `taskpilot-api:v6` |
| `frontend.yaml` | ConfigMap + Deployment + Service | nginx serving `index.html` |
| `ingress.yaml` | 2× Ingress | `landing-ingress` (paths `/` + `/api`) and `grafana-ingress` (host `grafana.local`, optional) |
| `hpa.yaml` | HPA v2 | 2–5 replicas at 50% CPU, 60s scaleDown stabilization |
| `pdb.yaml` | PodDisruptionBudget | `minAvailable: 2` on `app=api` |
| `netpol.yaml` | 5× NetworkPolicy | default-deny + DNS + api + postgres + landing |

## Why `--metric-resolution=15s`

metrics-server enforces `resolution >= kubelet-request-timeout`. The default `kubelet-request-timeout` is `10s`, so minimum resolution is `>10s` → **15s**. `2s` and `10s` both panic on start with:

```text
panic: metric-resolution should be larger than kubelet-request-timeout
```

Consequences for the UI:

- **1s** event log updates — these are client-side state diffs, not metrics
- **~15s** CPU/memory refresh — bounded by metrics-server scrape interval
- **20–40s** HPA scale-up — combines metrics resolution + HPA control loop

## Canary mechanism

```yaml
# api-canary-ingress adds ONE annotation over the stable route
nginx.ingress.kubernetes.io/canary: "true"
nginx.ingress.kubernetes.io/canary-weight: "10"   # or "20"
```

Ingress-nginx splits traffic by weight — no service mesh, no sidecar. The canary is a separate `Deployment` + `Service` + `Ingress`:

| Resource | Name | Notes |
|---|---|---|
| Deployment | `api-canary` | 1 replica, image `taskpilot-api:v7`, label `app: api-canary` |
| Service | `api-canary` | selector `app: api-canary`, port 80 → 8000 |
| Ingress | `api-canary-ingress` | path `/api`, canary-weight annotation |

Promote (2 steps, both API-driven):

1. `PATCH` main `deployment/api` → `taskpilot-api:v7` (triggers rolling update, 0 downtime)
2. Delete `api-canary-ingress` + `api-canary` Service + `api-canary` Deployment

Abort: just step 2 (main deployment untouched).

Rollback: same as promote but `image → taskpilot-api:v6`.

## NetworkPolicy rules

| Policy | Effect |
|---|---|
| `default-deny-all` | Deny all ingress + egress for every pod in `default` |
| `allow-dns` | Every pod can reach kube-dns (53/UDP+TCP) in `kube-system` |
| `api-netpol` | `app in (api, api-canary)`: ingress from ingress-nginx (8000) and node CIDR (kubelet probes); egress to Postgres (5432), Kubernetes API (10.96.0.0/12:443), node CIDR (6443) |
| `postgres-netpol` | `app=postgres`: ingress only from `app in (api, api-canary)` on 5432 |
| `landing-netpol` | `app=landing`: ingress only from ingress-nginx namespace on 80 |

Verified with `nettest` (busybox): `wget api/api/health` → BLOCKED, `nc postgres 5432` → BLOCKED.