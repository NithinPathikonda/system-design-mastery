# API Design

## In one minute
An API is a promise that is hard to take back. A good one is predictable, **safe to retry**, returns lists in pages, and can grow without breaking existing clients.

## How it works
| Style | Strength | Weakness | Fits |
|---|---|---|---|
| REST | Familiar, cacheable, easy to try | Several calls for one screen | Public APIs |
| gRPC | Typed, compact, streaming | Hard to use directly from browsers | Between your services |
| GraphQL | The client asks for exactly what it needs | Caching and cost control are harder | Many different screens over the same data |

**Idempotency**: repeating a request has the same effect as sending it once. `GET`, `PUT` and `DELETE` are defined that way; `POST` is not. For a `POST` that must not repeat, the client sends an `Idempotency-Key`:
1. Save the key with a hash of the request, using a unique constraint.
2. First time: do the work and store the response in the same transaction if possible.
3. Same key again: return the stored response. Same key with a different body: reject it.

**Pagination**
- *Offset* (`?page=500`): simple, but deep pages are slow, and items shift when rows are added.
- *Cursor* (`?after=<last created_at, id>`): stays fast and stable, but cannot jump to page 500.

**Status codes that matter**: `201` created, `202` accepted and still working, `400` bad request, `401` not logged in, `403` not allowed, `404` not found, `409` conflict, `429` too many requests, `503` try later.

**Avoiding lost edits**: send an `ETag` with the data. The client returns it in `If-Match`; if the data changed since, reply `412`.

**Changing an API**: adding optional fields is safe. Removing, renaming or changing meaning needs a new version such as `/v2`, and a period where both work.

## Use cases
| Case | Design | Why |
|---|---|---|
| Create a payment | `POST /payments` with an idempotency key | Networks fail after the charge, and clients retry |
| Infinite feed | Cursor pagination | New posts keep arriving |
| Create a large report | `202` with a job URL to check | It takes longer than a request should |
| Upload a video | Give the client a signed storage URL | Large files bypass your servers |

## When not to use it
- **GraphQL** for a small app with one client: REST needs less machinery.
- **A new version for each change**: old ones must be maintained. Prefer additions.
- **One call per tiny item**: add a batch endpoint when clients loop.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Fine-grained endpoints | Reusable | Many round trips |
| One endpoint per screen (BFF) | Fast screens | An extra layer to maintain |
| Strict validation | Finds client mistakes early | Clients must match it exactly |

## What goes wrong
- **Double charge** from a retry after a timeout. Fix: idempotency keys.
- **`200 OK` with an error inside**: monitoring and clients think it worked. Fix: use proper status codes.
- **No page limit**: one client asks for everything. Fix: enforce a maximum size.
- **Seeing other people's data** by changing an id in the URL. Fix: check ownership on every request.

## Interview questions
1. **A client times out while paying. What should it do?** Retry with the same idempotency key. It either gets the first result or completes the payment once.
2. **PUT or PATCH?** `PUT` replaces the whole resource and is idempotent. `PATCH` changes part of it, and is idempotent only if you design it so.
3. **Why does cursor pagination need a unique tie-breaker?** Two rows can share `created_at`. Adding `id` stops items being skipped or repeated.
4. **How do you remove a field safely?** Announce it, measure who still reads it, offer the replacement, and remove it in a new version.
5. **How long do you keep idempotency keys?** Longer than any client may retry; *24 hours* is a common choice. State it in the documentation.
6. **What is a good error response?** A correct status code, a stable error code for programs, a clear message for people, and a request id for support.
