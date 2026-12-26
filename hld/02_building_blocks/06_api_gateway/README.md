# API Gateway and Service Discovery

## In one minute
An API gateway is the single front door to your services. It handles what every request needs, such as TLS, login checks, limits and routing, so services do not each rebuild it. **Service discovery** tells callers where healthy copies of a service are.

## How it works
```mermaid
graph LR
    M[Mobile] --> G[Gateway: TLS, login, limits, routing]
    W[Web] --> G
    G --> O[Orders]
    G --> U[Users]
    G --> S[Search]
    R[(Service registry)] -.->|healthy addresses| G
    O -.->|register, heartbeat| R
```
**Order of steps**: end TLS → give a request id → check size → check the token → apply limits → route with a timeout → record metrics. Reject cheaply before doing expensive work.

| | Handles | Example |
|---|---|---|
| Load balancer | Spreads load over copies of one service | NLB |
| API gateway | Traffic from outside to many services | Kong, AWS API Gateway, Envoy-based |
| Service mesh | Traffic between your services | Istio, Linkerd |

**Discovery**: in Kubernetes a Service gives one stable name, and the platform tracks healthy pods. Elsewhere, services register in a system such as Consul and send heartbeats.

**Backend for frontend (BFF)**: a thin gateway per client type that combines several calls into the shape that screen needs.

## Use cases
| Case | Why it fits |
|---|---|
| Public API with plans and keys | Limits and usage counts in one place |
| Splitting a monolith | Route `/orders` to the new service and the rest to the old one |
| Slow mobile networks | A BFF replaces six calls with one |
| Gradual release | Send 5% of traffic to the new version |

## When not to use it
- **One service**: a load balancer or reverse proxy is enough.
- **Calls between your own services**: sending them back through the outer gateway adds delay and load.
- **Business rules**: a gateway full of pricing logic becomes a new monolith.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Central gateway | Consistent rules | One more step, and a critical part |
| Managed gateway | Little to operate | Cost per request, product limits |
| Service mesh | Uniform encryption, retries and metrics | Extra proxies and complexity |

## What goes wrong
- **Gateway down means everything down**. Fix: several stateless copies in different zones.
- **One slow service uses every connection**. Fix: a separate limit and timeout per route.
- **Services trust a header like `X-User-Id`** that an attacker sends. Fix: the gateway removes it from outside requests, and services accept traffic only from the gateway or verify a signed token.
- **Wrong routing change breaks all traffic**. Fix: check configuration automatically and release it in steps.
- **Old addresses in the registry**. Fix: heartbeats, and callers that retry on another copy.

## Interview questions
1. **Gateway or load balancer?** A load balancer spreads requests over copies. A gateway also understands users, routes and policies. They are often used together.
2. **Where is permission checked?** The gateway checks who you are. The service checks whether you may touch that object.
3. **How do you keep the gateway fast?** No heavy work, verify signed tokens locally, cache keys, and keep connections open.
4. **Who combines data from several services?** A BFF or a dedicated service, with parallel calls, a deadline, and partial results if an optional part fails.
5. **Client-side or server-side discovery?** Client-side saves a step but needs logic in each language. Server-side is simpler for callers.
6. **When does a service mesh pay off?** With many services in several languages that all need the same encryption and traffic rules.
