# GraphQL

## In one minute
In REST, the **server** decides what each URL returns. In GraphQL, the server publishes one typed schema and the **client** asks for exactly the fields it needs, across several objects, in one request. That suits products with many different screens. The price is that the server must control how expensive a query may be, and ordinary HTTP caching no longer works by itself.

## How it works
```graphql
type Query { order(id: ID!): Order }
type Order { id: ID!  total: Int!  customer: Customer!  items(first: Int!, after: String): ItemConnection! }
```

A client asks for one screen's data:

```graphql
query { order(id: "42") { total customer { name } items(first: 20) { edges { node { title } } } } }
```

- **Query** reads, **mutation** writes, **subscription** pushes updates. Fields of a query may be resolved in parallel, but the top-level fields of a mutation run **one after another**.
- A **resolver** is the function that fills one field. The server walks the query and calls resolvers.
- **Partial results**: the answer can have both `data` and `errors`. HTTP still says 2xx, so clients must read `errors`.
- `!` means "never null". If such a field fails, the null moves up to the nearest parent that may be null.

**The N+1 problem.** Asking for 50 orders and each customer means 1 query for the orders plus 50 for the customers: 51. A **DataLoader** waits a moment, collects the 50 ids and sends one query, so the total is 2.

```mermaid
sequenceDiagram
    participant C as Client
    participant G as GraphQL server
    participant L as DataLoader (one per request)
    participant DB as Database
    C->>G: orders(first: 50) with customer name
    G->>G: check login, depth and cost limits
    G->>DB: select 50 orders
    DB-->>G: 50 rows
    loop each order
        G->>L: load(customer_id)
    end
    L->>DB: select customers where id in (50 ids)
    DB-->>L: rows
    L-->>G: customers in the order they were asked for
    G-->>C: data, plus errors for fields that failed
```

### REST, gRPC or GraphQL?
| Question | REST | gRPC | GraphQL |
|---|---|---|---|
| Who chooses the response shape? | Server | Server | Client |
| Best for | Public APIs, simple resources | Fast typed calls between services | Many screens over connected data |
| HTTP caching | Works well for `GET` | Not practical | Needs extra work |
| Streaming | SSE or WebSocket beside it | Built in, both directions | Subscriptions |
| Main worry | Too much or too little data per call | Browsers need a proxy layer (gRPC-Web) | Expensive queries, N+1 |

## Use cases
| Case | Why it fits |
|---|---|
| Mobile and web apps that show different parts of the same data | Each asks only for its own fields, with no new endpoint per screen |
| A product page joining price, stock, reviews and seller | One round trip instead of several over a slow mobile network |
| One API in front of many teams' services | Each team owns part of the schema, and a gateway joins them (federation) |
| Partner dashboards with changing needs | New combinations of fields need no server release |

## When not to use it
- **One small app with simple screens**: REST needs less machinery.
- **Calls between your own services**: use gRPC. The shape is fixed and speed matters more.
- **File upload and download**: use a signed storage URL, and pass only its id through GraphQL.
- **Public content that a CDN should cache**: plain `GET` URLs are far simpler.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Client chooses fields | No wasted data, fewer endpoints | The server cannot predict every query |
| One endpoint | Simple to connect to | URL-based caching, metrics and rate limits stop being useful |
| Evolving one schema | Add fields without versions | Old fields stay until usage reaches zero |
| Allow only saved queries | Safe and cacheable | Clients must register queries at build time |
| Federation | Teams work independently | The gateway is one more critical service, and a query may cross many teams |

## What goes wrong
- **One query brings down the database.** `friends(first: 100)` nested three deep can ask for 100 × 100 × 100 = 1,000,000 people. Fix: maximum depth, a cost score per field, a required `first` with an upper limit, and a timeout.
- **Rate limits by request count are useless**, because one request can be tiny or huge. Fix: limit by query cost.
- **Private data leaks through another path.** The rule was on `order`, but `customer { orders }` also reaches it. Fix: check permission in the business layer for each object, not in one resolver.
- **One user sees another's data** because a DataLoader cache was shared. Fix: create loaders per request.
- **Dashboards stay green while users see errors**, since partial failures return 2xx. Fix: measure errors by operation name and field.
- **A retried mutation runs twice.** GraphQL gives no protection here. Fix: an idempotency key in the input.

## Interview questions
1. **When would you choose GraphQL over REST?** When many clients need different shapes of connected data and round trips are costly. For one client or simple resources, I would keep REST.
2. **What is N+1 and how do you fix it?** One query for a list, then one more per item. Batch by key within the request (DataLoader), or load the join up front when the query asks for it.
3. **How do you stop an abusive query?** For your own apps, accept only saved queries. For the public, use depth and cost limits, page size limits, timeouts and limits per user by cost.
4. **How do you cache it?** Clients cache objects by type and id. The server caches inside resolvers. Saved queries sent as `GET` with a hash can be cached by a CDN if the answer is public.
5. **How do you change the schema safely?** Add fields freely. To remove one, mark it `@deprecated`, watch usage per client, and delete it at zero. Making a nullable output field non-null is safe for clients, but the reverse is a breaking change.
6. **How do you page through a list?** With cursors: `first` and `after`, returning `pageInfo`. Offsets skip or repeat rows when data changes.
7. **Is GraphQL a database language?** No. It is an API layer, and each resolver can call a database, a cache or another service.

Related: [API design](../09_api_design/README.md), [networking protocols](../05_networking_protocols/README.md), [API gateway](../../02_building_blocks/06_api_gateway/README.md).
