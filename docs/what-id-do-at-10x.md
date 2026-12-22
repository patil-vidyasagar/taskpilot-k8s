# What I'd do at 10× scale

## Compute

- **EKS managed control plane** instead of kind
- **Karpenter** for node autoscaling — HPA scales pods, Karpenter scales nodes
- **IRSA** (IAM Roles for Service Accounts) instead of local ServiceAccount tokens
- **m5.large+** nodes — no memory pressure, no swap-driven freezes
- PodDisruptionBudget + topology spread constraints across 3 AZs

## Delivery

- **ArgoCD** — pull-based GitOps, commit → auto-sync, no `kubectl set image` from inside pods
- **Argo Rollouts** — canary with automated analysis queries (Prometheus metrics); replaces my manual soak gate
- **GitHub Actions** CI: build → Trivy image scan → push to GHCR → ArgoCD auto-deploy
- **Sealed Secrets / External Secrets Operator** backed by AWS Secrets Manager
- Image references pinned by **digest**, not tag, so pushes are immutable

## Observability

- **Prometheus** (kube-prometheus-stack) + **Grafana** + Alertmanager
- **OpenTelemetry** tracing through ingress → API → Postgres
- SLOs + error budgets; multi-window burn-rate alerts instead of static thresholds
- CloudWatch Container Insights for AWS-managed metrics as a second source

## Data

- **RDS Postgres** (managed, multi-AZ) instead of in-cluster Postgres
- Automated backups + point-in-time recovery
- Secrets in AWS Secrets Manager, not K8s Secrets

## Networking

- **AWS ALB** + ACM certificates instead of self-managed ingress-nginx
- **Cilium** for L3/L7 NetworkPolicy enforcement (eBPF, better visibility than kindnet)
- Private EKS cluster, bastion or SSM Session Manager for admin access
- **AWS WAF** in front of the ALB

## IaC

- **Terraform** for cluster + AWS resources (VPC, EKS, RDS, ECR, IAM, ALB)
- **Terragrunt** for env DRY (`dev` / `staging` / `prod`)
- **OPA/Conftest** + **Checkov** in CI to block insecure manifests
- **Infracost** bot on PRs showing monthly cost delta
- **tflint** + `terraform validate` in CI

## Multi-tenancy

- Namespace per team with `ResourceQuota` + `LimitRange`
- RBAC scoped per tenant; no `cluster-admin` for workloads
- Per-namespace default-deny NetworkPolicy

## Cost

- Spot nodes for non-critical workloads (Karpenter native)
- Right-sizing via VPA recommendations
- Cost-allocation tags per service; monthly cost dashboard
- Infracost estimate on every PR

## Reliability

- Multi-region failover via Route53 health checks
- Chaos experiments via AWS Fault Injection Simulator (FIS)
- Postmortem template + on-call runbooks per alert
- Regular backup restore drills from RDS snapshots

## Security

- Least-privilege IAM per service via IRSA
- Admission controller enforcing: no `latest` tags, no root containers, resource limits required
- Image signing (cosign) + policy verification in admission
- Regular dependency scans (Trivy + Dependabot)
- GitHub OIDC federation for CI → AWS (no static access keys)