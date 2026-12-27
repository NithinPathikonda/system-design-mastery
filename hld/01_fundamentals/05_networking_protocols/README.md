# Networking Protocols and Communication Patterns

## In one minute
Pick the simplest protocol that fits the direction of data. **HTTP request/response** covers most needs. Use **SSE** when only the server pushes, **WebSocket** when both sides talk constantly, **gRPC** between your own services, and a **message queue** when the caller need not wait.

**Picture it**: ways to talk in a company. You ask at a desk and get one answer (HTTP). You listen to live announcements (SSE). You are on a phone call where both can speak at any time (WebSocket). Departments send each other forms with fixed fields (gRPC). You leave a note in a tray and walk away (message queue).

**Where the picture stops**: One announcement reaches everybody through one loudspeaker. With SSE every listener has their own open connection, so a million listeners cost a million connections.

## How it works
**Opening a page**: DNS finds the address → TCP handshake (1 round trip) → TLS 1.3 handshake (1 more) → request and response. Reusing connections avoids paying this each time.

| | TCP | UDP |
|---|---|---|
| Delivery | Ordered, lost data is resent | No promise |
| Setup | Handshake | None |
| Typical use | Web, databases | DNS, live calls, and QUIC is built on it |

| Version | Main change | Remaining weakness |
|---|---|---|
| HTTP/1.1 | Connection reuse | In practice one request at a time per connection |
| HTTP/2 | Many streams on one connection, smaller headers | One lost TCP packet stalls every stream |
| HTTP/3 | Runs on QUIC over UDP; streams are independent | Some networks block UDP, so clients need a fallback |

HTTP/2 also defined server push, but [Chrome turned it off by default from version 106](https://developer.chrome.com/blog/removing-push). Use preload hints or `103 Early Hints` instead.

| Pattern | Direction | Notes |
|---|---|---|
| Short polling | Client asks on a timer | Simple; wasteful if changes are rare |
| Long polling | Server holds the request until there is news | Works almost everywhere |
| SSE | Server → client | Plain HTTP, text only, reconnects by itself in browsers |
| WebSocket | Both ways | Small frames; you handle reconnects and routing |
| gRPC | Both ways, typed | Protocol Buffers over HTTP/2; browsers need a gRPC-Web proxy |
| Webhook | Server → another company's server | They must verify, retry and remove duplicates |

## Use cases
| Case | Choice | Why |
|---|---|---|
| LLM answer streaming | SSE | One direction, plain HTTP |
| Chat, shared editing | WebSocket | Frequent messages both ways |
| Order service → payment service | gRPC | Typed contracts, deadlines, low overhead |
| Payment finished → merchant | Webhook | You cannot keep a connection to every merchant |
| Job status every 30 s | Short polling | Simplest thing that works |
| Video call | UDP-based (WebRTC) | A late packet is useless, so do not resend it |

## When not to use it
- **WebSocket** for ordinary forms and pages: you lose caching and simple load balancing.
- **gRPC** for a public API used by unknown clients: REST is easier to try and debug.
- **Raw UDP** unless you are ready to build ordering, loss handling and congestion control.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Persistent connections | Instant push | Servers hold state; deploys must drain connections |
| Binary formats | Smaller and faster | Not readable without tools |
| TLS 0-RTT resume | Saves a round trip | Early data can be replayed, so use it only for safe requests |

## What goes wrong
- **Reconnect storm**: a WebSocket server restarts and all clients return at once. Fix: random, growing delays.
- **Idle connections cut** by proxies. Fix: regular ping messages.
- **Missed messages** while offline. Fix: number messages, and let the client ask for everything after the last one it saw.
- **Old DNS answers**: some clients keep an address past its TTL. Fix: keep the old address working during moves.

## Interview questions
1. **WebSocket or SSE for live scores?** SSE. Only the server sends, and reconnecting is built in.
2. **A user is connected to server 7. How does a message reach them?** Keep a shared map from user to server, or publish to a channel that server 7 listens to.
3. **Why is HTTP/3 better on mobile?** Loss on one stream does not stop others, and a connection can survive a change from Wi-Fi to mobile data.
4. **Is TCP delivery enough to know the message was processed?** No. It only says the bytes reached the other machine. You need an application-level acknowledgement.
5. **How do you deploy servers that hold 100,000 sockets each?** Stop sending new connections, ask clients to reconnect gradually, then stop the server.
6. **How do you secure a webhook?** Sign the body with a shared secret, include a timestamp to stop replays, and let the receiver ignore repeated event ids.
