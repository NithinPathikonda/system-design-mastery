# System Design: Video Streaming (YouTube / Netflix)

## 1. Requirements & Scope
- **Functional**: upload large videos; process them into several qualities; play on any device with quality that adapts to the network; search and view counts.
- **Non-functional**: playback starts < 2 s; rebuffering is rare; uploads survive network breaks; no uploaded video is lost; 99.99% for playback.
- **Out of scope**: recommendations ([see the AI design](../../../ai_ml/hld/03_recommendation_system/design.md)), live streaming.

A YouTube-like product has many uploads and a huge long tail. A Netflix-like one has a small catalogue prepared in advance. State which one you are designing; this page is the upload-heavy case.

---

## 2. Scale & Back-of-the-Envelope Estimation
| Item | Calculation | Result |
| :--- | :--- | :--- |
| Video uploaded | *500 hours per minute* × 1,440 | 720,000 hours/day |
| Source storage | 720,000 × *1 GB per hour* | ~720 TB/day |
| With renditions | *about 3× the source in total* | ~2 PB/day |
| Concurrent viewers | *1B watch hours/day* ÷ 24 | ~42M on average |
| Outgoing bandwidth | 42M × *2 Mb/s* | ~80 Tb/s on average |

**Reading the numbers**: outgoing bandwidth is enormous, so a CDN is essential and the hit ratio decides the cost. Storage grows without limit, so rarely watched videos need cheaper storage.

---

## 3. API Contracts & Data Schema
- `POST /v1/uploads` `{title, size}` → `{video_id, part_urls}` (signed multipart upload)
- `POST /v1/uploads/{id}/complete`
- `GET /v1/videos/{id}` → metadata and manifest URL (signed if private)
- `POST /v1/videos/{id}/watch-events`

```sql
videos(video_id PK, owner_id, title, status, duration_s, visibility, created_at)
renditions(video_id, resolution, codec, bitrate, manifest_key, status)
processing_tasks(task_id PK, video_id, segment_no, rendition, status, attempts)
```

---

## 4. High-Level System Architecture
```mermaid
graph TD
    U[Uploader] -->|signed URL| Raw[(Raw object storage)]
    Raw --> E[Event queue] --> Split[Split into chunks]
    Split --> Tasks[Task queue] --> W[Transcode workers]
    W --> Out[(Segments and manifests)]
    W --> Meta[(Metadata DB)]
    V[Viewer] --> API[Video API] --> Meta
    V --> CDN[CDN edge] --> Shield[Origin shield] --> Out
```

### Key flow
```mermaid
sequenceDiagram
    actor U as Uploader
    participant API as Video API + Metadata DB
    participant Raw as Raw object storage
    participant Q as Task queue
    participant W as Transcode workers
    participant Out as Segments and manifests
    U->>API: POST /v1/uploads (title, size)
    API-->>U: video_id + signed part_urls
    U->>Raw: upload the parts (resend only missing ones)
    U->>API: POST /v1/uploads/{id}/complete
    Raw--)Q: check the file, split it, add one task per segment and rendition
    Q->>W: lease a task (video_id, segment_no, rendition)
    alt task succeeds
        W->>Out: write the segment under a name built from the task
        W->>API: mark the task done
        Note over API,Out: when a rendition is complete, publish it (low resolution first)
    else worker dies
        Note over Q,W: the lease expires and another worker redoes the task, overwriting the same name
    else file is corrupt or hostile
        W->>API: mark the video failed after a few attempts
    end
```

**Say while drawing:** Video bytes go straight to object storage through signed URLs. Small leased tasks run in parallel, and because the output name comes from the task, repeating one after a crash is harmless.

---

## 5. SDE-III Deep Dives & Bottlenecks
### Processing as a graph of tasks
Check the file → split at key frames → encode every chunk for every rendition in parallel → join playlists → thumbnails → mark ready. One failed chunk retries alone. Tasks are safe to repeat because the output name is derived from `(video, chunk, rendition)`. Publish the low resolution first so the video appears quickly.

### Adaptive bitrate streaming
The video is cut into segments of a few seconds in several bitrates. A **manifest** (HLS or MPEG-DASH) lists them, and the player picks the next segment's quality from its measured speed and buffer. Segments are ordinary HTTP files, so any CDN can cache them. Short segments adapt and start faster; long ones compress and cache better.

### CDN and the long tail
Popular videos hit the edge. For rare ones, an **origin shield** collects edge misses, so storage is asked once. Push expected hits (a new release) to edges before launch. Big providers may place servers inside internet providers' networks.

### Storage cost
Move old, rarely watched videos to colder storage and keep fewer renditions of them; re-create the others on demand. Newer codecs (such as AV1) save bandwidth but cost much more to encode, so use them for popular videos first.

### View counts
Views arrive in huge numbers and can be slightly late. Put events on a log, count in windows, filter bots, and write totals periodically. Keep raw events so counts can be recalculated.

### Failure modes
| Failure | Response |
| :--- | :--- |
| Worker dies mid-chunk | Task lease expires; another worker redoes it |
| Corrupt or hostile upload | Validate and process in an isolated sandbox; stop after a few attempts |
| CDN region down | Route players to another edge or CDN |
| Metadata DB slow | Serve cached metadata; playback continues from CDN |
| Upload interrupted | Resume by sending only the missing parts |

---

## 6. Interview Checklist
- [ ] Uploads go directly to object storage
- [ ] Parallel, retryable transcoding
- [ ] Explained manifests and adaptive quality
- [ ] CDN bandwidth and cost quantified
- [ ] Plan for rarely watched content
