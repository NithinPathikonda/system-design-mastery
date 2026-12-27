# Kubernetes and Service Mesh

## In one minute
You tell **Kubernetes** what you want ("5 copies of this container, reachable by this name") and it keeps working to make that true: it places containers on machines, restarts failed ones and replaces old versions. A **service mesh** is an optional layer that handles calls *between* services, such as encryption, retries and traffic splitting, without changing each service's code. In a design interview you need to know what they give you and what stays your job.

## How it works
| Object | What it is |
|---|---|
| **Pod** | One or more containers that run together and share an address. It is temporary |
| **Deployment** | Keeps N identical pods running and rolls out new versions |
| **StatefulSet** | Pods with a stable name and their own disk, for databases and brokers |
| **Service** | One stable name and address in front of changing pods |
| **Ingress / Gateway API** | Brings outside HTTP traffic in |
| **ConfigMap / Secret** | Settings and sensitive values given to pods |

Everything is a **control loop**: compare what is wanted with what exists, act on the difference, repeat.

```mermaid
flowchart LR
    Dev[Deployment: 5 copies of v2] --> API[API server]
    API <--> E[(etcd: wanted and actual state)]
    API <--> CM[Controllers: compare and create pods]
    API <--> S[Scheduler: choose a machine]
    API <--> K[Kubelet on each machine: run and probe]
    K --> P[Pods]
    U[User] --> GW[Gateway / Ingress] --> SV[Service: stable name] -->|only ready pods| P
```

**Three probes, three jobs**
| Probe | Question | On failure |
|---|---|---|
| Startup | Has it finished starting? | Restart after the limit. The other two wait for it |
| Liveness | Is it stuck for good? | Restart the container |
| Readiness | Can it take traffic now? | Stop sending traffic, no restart |

**Requests and limits.** The scheduler places a pod using its *requests*. A container over its CPU *limit* is slowed down. One over its memory *limit* is killed.

**Autoscaling.** The Horizontal Pod Autoscaler uses `wanted = ceil(current × measured ÷ target)`. *Example*: 10 pods at 90% CPU with a 60% target → ceil(10 × 90 ÷ 60) = 15. The percentage is measured against the CPU **request**, so without a request it cannot scale on CPU.

**Stopping a pod.** Two things start at about the same time: the pod is taken out of the Service, and its container is told to stop (`SIGTERM`). After the grace period (30 s by default) it is killed. News of the removal takes a moment to spread, so new requests can still arrive. Keep serving briefly, then finish the open requests and exit.

**Service mesh.** A proxy handles each service's network calls, either beside every pod (**sidecar**) or shared on each machine (**sidecarless**). A control plane sends the proxies their rules and certificates.

## Use cases
| Case | What helps | Why |
|---|---|---|
| Twenty stateless services, several releases a day | Deployments with rolling updates | Same safe release process for each |
| Traffic that doubles every evening | Horizontal autoscaling plus adding machines | Pay for the peak only at the peak |
| Every internal call must be encrypted | Mesh with mutual TLS | No need to change 20 services in 4 languages |
| Send 5% of traffic to a new version | Mesh or gateway traffic splitting | A share of requests, not a share of pods |
| Nightly batch jobs | CronJob and Job | Built-in retries. The job must be safe to run twice |

## When not to use it
- **A small team with a few services**: a managed container or serverless platform is less work.
- **Your main database**, unless your team has the skill to run it: a managed database is usually safer.
- **A mesh for five services in one language**: a shared client library is enough.
- **As a security wall between customers who do not trust each other**: a namespace is a grouping, not strong isolation. Use separate clusters or machines.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Kubernetes instead of plain machines | Self-repair, one way to release everything | Much to learn, upgrades to plan |
| Requests much higher than real use | Safe from noisy neighbours | You pay for idle machines |
| No memory limit | Fewer killed containers | One leak can hurt the whole machine |
| Sidecar mesh | Strong separation per pod | Extra memory and delay for every pod |
| Sidecarless mesh | Less overhead | Shared proxy, so one failure touches more pods |
| Retries in the mesh | Same rule everywhere | It cannot know if a request is safe to repeat |

## What goes wrong
- **A slow database restarts every pod.** The liveness probe checked the database, so all pods "failed" together. Fix: liveness checks only the process itself. Be careful with shared dependencies in readiness too, or all pods leave at once.
- **Errors at every release.** Pods exit immediately on `SIGTERM`. Fix: a short delay before stopping, finish open requests, and make readiness honest.
- **gRPC traffic goes to one pod.** A normal Service picks a pod per *connection*, and gRPC keeps one connection for many calls. Fix: balance per request, in the client, a proxy or a mesh.
- **Retries multiply.** If 3 layers each try 3 times, one call can become 3 × 3 × 3 = 27. Fix: retry in one layer, with a retry budget.
- **Autoscaling does not help** because the real limit is database connections. Fix: scale on the right metric, set a maximum, and use a connection pool in front.
- **Secrets are readable.** By default, Secret values are only base64-encoded and are stored unencrypted in etcd. Fix: turn on encryption at rest, limit access, or use an external secret manager.

## Interview questions
1. **Pod, Deployment, Service: what is each for?** A pod runs the containers, a Deployment keeps the right number and version of pods, and a Service gives them one stable address.
2. **Liveness or readiness?** Liveness failure restarts the container. Readiness failure only stops traffic. A warming cache is a readiness matter, a deadlock is a liveness matter.
3. **How do you release with no errors?** New pods take traffic only when ready, old pods drain before exit, database changes work with both versions, and you can roll back quickly.
4. **What happens when a machine dies?** After a waiting time, its pods are marked for replacement and new ones start elsewhere. Meanwhile the other copies must carry the load, so spread them over machines and zones.
5. **What does a PodDisruptionBudget do?** It limits how many pods planned work, such as a machine upgrade, may take down together. It cannot prevent crashes.
6. **Gateway or mesh?** A gateway handles traffic entering from outside: login, limits, routing. A mesh handles traffic between services inside. Many systems have only a gateway.
7. **Does mutual TLS replace authorisation?** No. It proves which service is calling. You still decide what that service and that user may do.

Related: [safe deployments](../19_multi_region_and_deploys/README.md), [load balancing](../07_load_balancing/README.md), [resilience](../12_resilience/README.md), [API gateway](../../02_building_blocks/06_api_gateway/README.md).
