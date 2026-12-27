# System Design: Real-Time Video Conferencing (Zoom / Google Meet)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design a global real-time video conferencing platform supporting 2 million concurrent participants across 1:1 calls, 25-person team meetings, and 1,000-participant all-hands calls with audio delay under 200 ms from mouth to ear."

## Try it first (45 min)
1. Why do real-time video apps split signaling (TCP/WebSocket) from media (UDP/SRTP), and why is UDP preferred over TCP for live audio/video?
2. Compare P2P Mesh, SFU, and MCU topologies—when does each one win, and how does Simulcast/SVC let an SFU serve both fiber and 3G viewers in the same call?
3. How do you scale a single 1,000-participant global meeting without saturating one server's NIC or shipping every camera across transoceanic links?
4. How do participants behind strict corporate NATs/firewalls connect (ICE/STUN/TURN), and what happens if an SFU node crashes mid-call?

Then compare with [design.md](./design.md).
