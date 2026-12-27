# Load Balancing and Reverse Proxies

## In one minute
A load balancer spreads requests over healthy servers, so you can add capacity and survive failures. **Layer 4** forwards connections without understanding them. **Layer 7** understands HTTP, so it can route by path, retry and apply rules.

**Picture it**: a person at the supermarket entrance who sends each customer to an open till. Layer 4 only sees that a customer has arrived. Layer 7 looks into the basket, and can send people with a parcel to the service desk. If a till stops working, nobody is sent there.

**Where the picture stops**: One customer means one short visit. On layer 4 a connection stays with its server, so a client that sends thousands of requests over one connection keeps one server busy while others are idle.

## How it works
```mermaid
graph TD
    U[Users] --> D[DNS or anycast]
    D --> L4[L4 balancers]
    L4 --> L7[L7 proxies: TLS, routing, limits]
    L7 --> A1[App 1]
    L7 --> A2[App 2]
    L7 -.->|health checks| A2
```

| | Layer 4 | Layer 7 |
|---|---|---|
| Sees | IP addresses and ports | Path, headers, cookies |
| Chooses per | Connection | Request |
| Can do | Any TCP or UDP protocol, very high throughput | Path routing, retries, authentication, compression |
| Cost | Little work per packet | Must decrypt and parse |
| Examples | AWS NLB, IPVS | AWS ALB, NGINX, Envoy (these two can also do L4) |

| Algorithm | Good for |
|---|---|
| Round robin | Similar servers and similar requests |
| Least connections | Long or uneven requests |
| Two random choices | Large fleets: pick two at random, use the less busy one |
| Consistent hashing | The same key should reach the same server, such as caches |

**Health checks**: a *liveness* check asks "should this process restart?" A *readiness* check asks "should it get traffic?" Keep them separate.

**Who balances the balancer?** Run at least two. They can share a virtual IP that moves to the standby in a few seconds (VRRP), be listed together in DNS, or announce the same address from many places (anycast).

## Use cases
| Case | Choice | Why |
|---|---|---|
| Public website | L7 | TLS, path routing and limits in one place |
| Game or database traffic | L4 | Not HTTP |
| Internal gRPC | L7 or client-side balancing | One connection carries many requests, so L4 would pin them all to one server |
| Cache servers | Consistent hashing | Keeps the hit ratio when servers change |

## When not to use it
- **Sticky sessions** to hide server state: load becomes uneven and a server loss logs users out. Put sessions in a shared store.
- **Automatic retries** for requests that are not safe to repeat, such as a charge without an idempotency key.
- **Another proxy layer** without a need: each adds latency and one more thing to configure.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Central balancer | Simple clients | Extra hop; must be highly available |
| Client-side balancing | No extra hop | Every client needs the server list and the logic |
| Aggressive health checks | Fast removal | Short hiccups remove good servers |

## What goes wrong
- **All servers marked unhealthy** because the check calls a shared database that is slow. Fix: check only the server itself, and keep sending traffic if most checks fail together.
- **A broken server looks attractive**: it fails fast, so it has the fewest connections. Fix: remove servers with high error rates.
- **Errors on every deploy**. Fix: stop new requests first, finish the current ones, then exit.
- **New server overloaded** with cold caches. Fix: raise its share slowly.

## Interview questions
1. **L4 or L7 for microservices?** L7, for per-request balancing, retries and path routing. Put L4 in front if you need very high connection rates.
2. **Why are gRPC calls landing on one pod?** HTTP/2 keeps one connection open and an L4 balancer only chooses once. Balance per request with an L7 proxy or in the client.
3. **What happens in consistent hashing when a server leaves?** Only its keys move, to its neighbours on the ring. Virtual nodes spread them over many servers.
4. **How do you remove the single point of failure?** Several balancers in different zones, with DNS, a floating IP or anycast in front.
5. **Round robin gives uneven load. Why?** Requests differ in cost or servers differ in size. Use least connections or weights.
6. **How do retries cause an outage?** Three layers that each try 3 times can turn one request into 27. Retry in one layer and set a retry budget.
