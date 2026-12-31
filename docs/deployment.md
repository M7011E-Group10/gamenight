# Deployment

Helm charts and Argo CD configuration live in the
[gitops repository](https://github.com/M7011E-Group10/gitops). Its README describes first-time cluster
setup and the secrets that must be created by hand.

| Address | What |
| --- | --- |
| <https://gamenight-dev.group-10-m7011e-ltu.se> | GameNight |
| <https://keycloak.group-10-m7011e-ltu.se> | Keycloak |

## From commit to cluster

```mermaid
flowchart LR
    pr["Pull request"] --> ci["CI: lint, tests, coverage, Trivy"]
    ci --> merge["Merge to main"]
    merge --> ci2["CI runs again"]
    ci2 --> img["Build images,<br/>push to GHCR"]
    img --> bump["Update image tag<br/>in gitops repo"]
    bump --> argo["Argo CD syncs<br/>the cluster"]
```

- **CI** (`.github/workflows/ci.yml`) tests each service in its own job against a real PostgreSQL and
  RabbitMQ. It fails if line coverage is below 80% for any backend service or the frontend. Trivy
  findings are reported to the Security tab and do not block a merge right now.
- **Delivery** (`.github/workflows/build-and-push.yml`) tags images with the commit SHA, so every
  deployment can be traced to a commit. To roll back, revert the tag change in the gitops repository.
- **Argo CD** applies whatever is in the gitops repository and undoes manual changes in the cluster.
  Automatic deletion is off for PostgreSQL, RabbitMQ and Keycloak, to protect the stored data.

## Kubernetes

| Helm chart | Contents | Namespace |
| --- | --- | --- |
| `gamenight` | Frontend and the four backend services | `gamenight-dev` |
| `postgresql` | Database for the services | `db` |
| `rabbitmq` | Message broker | `rabbitmq` |
| `keycloak` | Keycloak and its own PostgreSQL | `keycloak` |

Each service is a separate Deployment, so it can be updated and restarted on its own. Everything runs
as a single replica, and the `Recreate` strategy means a service is briefly unavailable while it updates.
Passwords and connection strings are Kubernetes Secrets and are not stored in Git.

## TLS certificates

Traefik terminates HTTPS for both addresses, using Let's Encrypt certificates managed by cert-manager:

1. Each Ingress names an issuer in the `cert-manager.io/cluster-issuer` annotation (`letsencrypt-prod`).
2. cert-manager requests a certificate and stores it in the Secret `gamenight-tls` or `keycloak-tls`.
3. Traefik serves the certificate from that Secret.
4. Certificates are valid for 90 days. cert-manager renews them automatically, by default when a third
   of the lifetime remains (about 30 days), so no manual step is needed.

To check status, or find out why a renewal failed:

```bash
kubectl get certificate -A
kubectl describe certificate gamenight-tls -n gamenight-dev
```

`letsencrypt-staging` should be used when experimenting. This is done in order to avoid Let's Encrypt's rate limits.

Known limitations:

<!--NOTE: We fix this by adding a redirect in TRAEFIK but I don't see a reason for it right now.-->
- Plain HTTP requests get a 404 rather than a redirect to HTTPS (note that this doesn't affect normal browser usage).
- Traffic inside the cluster (ingress to services, PostgreSQL, RabbitMQ) is not encrypted.
- The ClusterIssuers are installed in the cluster but not defined in the gitops repository.
<!--TODO: Changing might be as simple as changing the lines below `args` in gitops/keycloak/templates/deployment.yaml as following:
args:
- start
- --http-enabled=true      # Traefik terminates TLS
- --http-port=8080
- --hostname={{ .Values.domain }}
- --proxy=edge
- --cache=local            # single replica, no clustering needed
- --import-realm
But I haven't tested yet.-->
- Keycloak runs in development mode (`start-dev`) since that's what's described in the course. --- MIGHT CHANGE LATER, EXPLAINED HOW ABOVE IN COMMENT
