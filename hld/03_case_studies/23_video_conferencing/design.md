# System Design: Real-Time Video Conferencing (Zoom / Google Meet)

## The idea
- **Hard part**: delivering live voice and video under 150–200 ms across 2M callers on varied networks without decoding every video stream.
- **Picture it**: a telephone switchboard instead of a film studio. A studio unpacks and redraws every camera feed. A switchboard plugs each cable straight to listeners—picking a small or sharp feed per listener and keeping voice clear.
- **Key idea**: *Selective Forwarding Units (SFUs)* split from WebSocket signaling. Callers send Opus audio plus *3 simulcast layers* over UDP/DTLS-SRTP; cascaded regional SFUs forward the right layer per viewer via TWCC, with TURN port-443 fallback.
- **Why the simple way fails**: a P2P mesh in a *50-camera* call forces every caller to upload 49 streams (`49 × 1 Mbps = 49 Mbps`), breaking home Wi-Fi. Decoding 2M streams on MCUs burns far more compute than ~572 forwarding SFUs (4 Tbps egress).
- **Remember**: "Split signaling from UDP media, forward simulcast layers on cascaded SFUs without decoding, and protect audio first."

---

## 1. Requirements & Scope
- **Functional**: create and join meetings by link/code; real-time audio, video, and screen sharing; support 1:1 calls, group meetings (*up to 50 active cameras*), and large town halls (*up to 1,000 participants* with active-speaker + paginated gallery view); optional server-side cloud recording; mute/unmute, host controls, and in-call text chat.
- **Non-functional**: mouth-to-ear audio latency < *150–200 ms* within the same region (audio always prioritized over video); graceful quality adaptation on packet loss or low bandwidth; 99.95% meeting join availability; media encrypted in transit (DTLS-SRTP), with optional end-to-end encryption (E2EE) mode where SFUs cannot read payloads (server-side recording is then impossible, because the server has no keys).
- **Out of scope**: PSTN telephone dial-in gateways, live AI transcription/translation, calendar scheduling UI.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Concurrent participants | *500,000 concurrent meetings* × *4 avg participants* | 2M concurrent participants |
| Signaling join rate | *500,000 meetings* ÷ *1,800 s avg* × *4 participants* | ~1,110 joins/s avg, ~5,550 joins/s peak (*5× at :00/:30*) |
| Fleet SFU ingress bandwidth | 2M participants × *1 Mbps avg uplink* | 2 Tbps aggregate ingress |
| Fleet SFU egress bandwidth | 2M participants × *2 Mbps avg downlink* | 4 Tbps aggregate egress |
| SFU nodes required | 4,000,000 Mbps ÷ *7,000 Mbps/node* (*70% of 10 Gbps NIC*) | ~572 active nodes (~900–1,000 with headroom + PoPs) |
| Cloud recording storage | *10M meetings/day* × *10% recorded* × *225 MB* (*1,800 s × 125 KB/s*) | 225 TB/day in object storage |

**Reading the numbers**: Signaling (~5,550 joins/s at top-of-hour `:00` and `:30` calendar spikes) is tiny compared to media (4 Tbps egress). Media servers (SFUs) are strictly **network-I/O and packet-rate bound**, not database bound—so the entire architecture separates a stateless, horizontally scalable control plane from geographically distributed, UDP-forwarding edge SFU clusters.

---

## 3. API Contracts & Data Schema
- **Control Plane (HTTPS + WebSocket)**:
  - `POST /v1/meetings` `{host_id, settings: {max_participants, e2ee, recording}}` → `201 {meeting_id, join_code}`
  - `POST /v1/meetings/{id}/join` `{user_id, client_region, capabilities}` → `200 {signaling_ws_url, join_token, ice_servers: [stun_urls, turn_creds]}`
  - WebSocket signaling messages (JSON over TLS):
    - `sdp_offer` / `sdp_answer` (WebRTC session description & codec negotiation)
    - `ice_candidate` (network endpoints discovered via STUN/TURN)
    - `roster_update`, `active_speaker_change`, `layer_subscription {publisher_id, preferred_layer: low|mid|high}`
- **Media Plane (UDP / DTLS-SRTP)**:
  - RTP media packets (Opus audio + VP8/VP9/H.264/AV1 video simulcast/SVC layers) + RTCP feedback (NACK, PLI, TWCC).

```sql
-- Control-plane metadata store (PostgreSQL, sharded by meeting_id)
meetings (
    meeting_id      UUID PRIMARY KEY,
    org_id          BIGINT NOT NULL,
    host_id         BIGINT NOT NULL,
    status          TEXT NOT NULL,          -- SCHEDULED | ACTIVE | ENDED
    e2ee_enabled    BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL,
    ended_at        TIMESTAMPTZ
);

-- Ephemeral live room state in Redis (per region / meeting)
-- room:{meeting_id}:sfus       -> SET of assigned regional SFU node_ids
-- room:{meeting_id}:roster     -> HASH user_id -> {sfu_id, muted, cam_on, role}
-- sfu:health:{region}          -> ZSET sfu_id -> score = egress_utilization_pct
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    ClientA[Client A: US-East] -->|WSS Signaling| Sig[Signaling & Room Service]
    ClientB[Client B: EU-West] -->|WSS Signaling| Sig
    Sig --> Meta[(Meetings DB + Redis Room State)]
    Sig -->|select least-loaded local SFU| Alloc[Media Router / SFU Allocator]
    ClientA <-->|UDP / DTLS-SRTP| SFU_US[Edge SFU: US-East]
    ClientB <-->|UDP / DTLS-SRTP| SFU_EU[Edge SFU: EU-West]
    ClientB -.->|UDP/TLS fallback if NAT blocks| TURN[TURN Relay Pool]
    TURN -.-> SFU_EU
    SFU_US <==>|Cascaded Backbone Media Trunk| SFU_EU
    SFU_US -->|optional recording feed| Rec[Recording Compositor / MCU]
    Rec --> Obj[(Object Storage: S3 / GCS)]
```

### Key flow
```mermaid
sequenceDiagram
    participant C as Client A
    participant Sig as Signaling Service
    participant Alloc as SFU Allocator
    participant SFU as Edge SFU
    participant Peer as Client B
    C->>Sig: POST /meetings/id/join (region, capabilities)
    Sig->>Alloc: pick healthy SFU in region for meeting_id
    Alloc-->>Sig: sfu_node_42, short-lived STUN/TURN credentials
    Sig-->>C: join_token, wss_url, ice_servers
    C->>Sig: WSS connect + SDP Offer + ICE candidates
    Sig->>SFU: allocate_participant(meeting_id, user_id, sdp_offer)
    SFU-->>Sig: SDP Answer + SFU ICE candidates
    Sig-->>C: SDP Answer + current roster
    alt UDP reaches the SFU
        C->>SFU: ICE connectivity checks + DTLS-SRTP handshake (UDP)
    else firewall blocks UDP
        C--xSFU: UDP checks fail
        C->>SFU: same handshake through TURN over TLS on port 443
    end
    SFU-->>C: media path established
    C->>SFU: send Opus audio + 3-layer video simulcast (180p, 360p, 720p)
    SFU->>Peer: forward audio + bitrate-matched layer (e.g. 360p)
    Note over SFU,Peer: TWCC feedback, SFU drops to 180p if congested
    Note over C,SFU: if the SFU dies, signaling names a new one and C connects again
```

**Say while drawing:** Signaling runs reliably over TLS/WebSocket to negotiate SDP, ICE candidates, and roster state, while real-time media flows over UDP/DTLS-SRTP directly to the closest Edge SFU. The SFU forwards packets without decoding video, dynamically picking each viewer's simulcast layer from RTCP congestion feedback.

---

## 5. SDE-III Deep Dives & Bottlenecks

### Topology selection: P2P Mesh vs. SFU vs. MCU
| Topology | Uplink per client | Server cost | Latency | Best fit |
| :--- | :--- | :--- | :--- | :--- |
| **P2P Mesh** | $N - 1$ streams | Near zero (STUN/TURN only) | Lowest | 1:1 calls (optionally 3-way) |
| **SFU** (Selective Forwarding Unit) | 1 stream (or 3 simulcast layers) | Low CPU, high NIC bandwidth | Low (+1 hop) | Group calls (*3–1,000+*) — primary architecture |
| **MCU** (Multipoint Control Unit) | 1 stream | Very high CPU/GPU (decode + mix + re-encode) | Higher (decoding, mixing and encoding add delay) | Cloud recording, legacy SIP hardware, very weak clients |

- **Why SFU wins**: Decoding and re-encoding 25 HD streams per meeting on an MCU destroys server density and adds frame-buffering latency. An SFU never **decodes** video. Each connection has its own SRTP keys, so it does decrypt each packet and encrypt it again for every receiver, which is far cheaper than video encoding. With E2EE (WebRTC encoded transforms / SFrame), clients add a second layer of encryption that the SFU cannot open.
- **Hybrid approach**: Start 1:1 calls P2P when both clients are reachable directly (or on an SFU from the start to avoid a disruptive P2P→SFU cutover when a 3rd person joins—many production platforms route directly through the SFU for predictable quality and fast join). Use an MCU worker *only* when a host clicks "Record to Cloud" or dials in a legacy conference room system.

### Adaptive bitrate: Simulcast, SVC, and audio-first degradation
In a single meeting, Alice is on 1 Gbps fiber viewing a 720p active speaker while Bob is on congested 4G viewing a 9-tile grid. Sending one fixed stream breaks one of them.
- **Simulcast**: Each camera sends *3* independent encodings to the SFU (e.g., *180p @ 150 kbps*, *360p @ 500 kbps*, *720p @ 1.5 Mbps*). Using **TWCC** feedback (transport-wide congestion control; REMB is the older alternative), the SFU tracks each receiver's available downlink and packet loss independently: it sends 720p to Alice's main speaker tile and 180p to Bob's small thumbnails—switching cleanly on keyframe boundaries (sending a **PLI** — Picture Loss Indication — to the sender when an instant keyframe is needed).
- **SVC (Scalable Video Coding, e.g., VP9 / AV1)**: Encodes a base layer plus spatial/temporal enhancement layers inside one bitstream; the SFU simply drops enhancement packets for weak receivers without requiring 3 separate sender encoders.
- **Audio-first rule**: Humans forgive a pixelated or paused video frame, but robotic or choppy audio ruins a meeting. Allocate a protected bandwidth floor (~*40–64 kbps* for Opus with in-band FEC) and pause incoming video tiles completely before ever starving audio packets.

### Cascaded multi-region SFUs & active-speaker forwarding for 1,000-person calls
A 1,000-participant all-hands cannot put all 1,000 WebRTC connections on one SFU NIC, nor should an SFU forward 1,000 video streams to every viewer.
- **Active-speaker + paginated gallery subscription**: Audio packets carry an RTP header extension (`RFC 6464` client-to-mixer audio level) so the SFU detects the top *3–5* loudest speakers without decoding Opus audio. Each receiver only subscribes to the active speaker (high layer) plus the *9–25* thumbnails currently visible on their screen (low layer); off-screen cameras are not forwarded at all.
- **Cascaded SFU tree across regions**: Participants connect to their nearest regional SFU (e.g., Mumbai, Frankfurt, Virginia). The regional SFUs form a relay trunk over a private cloud backbone: if only 2 people in Frankfurt are currently speaking or visible to Virginia viewers, `SFU_EU` forwards only those *2* streams once over the trunk to `SFU_US`, which then fans them out locally to all 400 Virginia viewers. This cuts transoceanic bandwidth by orders of magnitude and keeps join latency low.

### NAT traversal (ICE/STUN/TURN) and mid-call SFU failover
- **ICE / STUN / TURN**: Clients gather host, server-reflexive (via STUN, RFC 8489), and relayed (via TURN, RFC 8656) candidates. Most home/mobile networks connect over UDP directly to the SFU's public IP; when a corporate firewall blocks all UDP, ICE falls back to **TURN over TCP/TLS on port 443**, mimicking HTTPS traffic so the call still connects (at slightly higher jitter/relay cost). Short-lived, time-limited HMAC TURN credentials scoped to a single session prevent open-relay abuse.
- **Graceful SFU crash recovery**: Every SFU sends *1 s* heartbeats to the Media Router / Redis health set. If `SFU-1` crashes mid-meeting:
  1. Connected clients detect missing DTLS/RTP packets within *2–3 seconds* (and Signaling detects the dead SFU heartbeat).
  2. Signaling assigns a healthy `SFU-2` in the same region and pushes a `reconnect_sfu` event over the existing WebSocket (which is hosted separately from the SFU!).
  3. Clients open a **new peer connection** to `SFU-2` and resume media in *a few seconds* while keeping the meeting ID, chat, and roster intact. An ICE restart alone is not enough: it finds a new network path to the *same* server, but `SFU-2` has different encryption keys and needs a new DTLS handshake.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Edge SFU process crashes mid-meeting | Signaling (decoupled from media) assigns participants to a healthy regional SFU and clients open a new peer connection (*a few seconds* of silence, no meeting drop) |
| Corporate firewall blocks all UDP | ICE automatically falls back to TURN over TCP/TLS on port 443; server monitors TURN % per region to scale relay capacity |
| Participant switches Wi-Fi to 5G mid-call | Client detects interface change and initiates WebRTC ICE restart with new network candidates without tearing down the session |
| Top-of-hour `:00` / `:30` join storm (*5×* signaling spike) | Stateless Signaling fleet autoscales on CPU/connection count; pre-warmed SFU capacity absorbs sudden room creation; non-critical features (thumbnails, chat history) shed load before audio joins |
| One participant has severe packet loss (*> 10%*) | SFU downgrades only that receiver's subscribed video layers (720p → 360p → 180p → audio-only) without degrading anyone else in the call |
| Inter-region backbone link degrades between cascaded SFUs | SFUs request lower simulcast layer across the trunk first and preserve Opus audio; routing control plane reroutes media trunks over alternate region pairs |

---

## 6. Interview Checklist
- [ ] Concurrent participants (2M), `:00/:30` signaling spike (~5,550 joins/s), 4 Tbps SFU egress, and per-node 10 Gbps NIC sizing shown
- [ ] Clear separation of TCP/WebSocket signaling plane from UDP/DTLS-SRTP media plane
- [ ] P2P vs. SFU vs. MCU trade-offs explained, including why SFUs avoid transcoding and support E2EE
- [ ] Simulcast/SVC + RTCP TWCC congestion control + audio-first bandwidth protection explained
- [ ] Cascaded regional SFUs + active-speaker/viewport subscription solve 1,000-participant scaling
- [ ] ICE/STUN/TURN port-443 fallback, ICE restart on network change, and a new peer connection on SFU crash covered
