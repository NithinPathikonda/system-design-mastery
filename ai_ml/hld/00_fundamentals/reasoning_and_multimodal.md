# Reasoning Models and Multimodal Systems

## In one minute
Standard LLMs spend fixed compute per token and read only text. **Reasoning models** trade extra inference time and money for accuracy by generating hidden "thinking" tokens before answering, controlled via **thinking budgets**. **Multimodal models** turn images and audio directly into tokens inside the same context window. In SDE-III system design, both come down to managing **token explosions**, **time-to-first-visible-answer**, and **routing** so only hard requests pay the heavy cost.

**Picture it**: Think of an accountant billed by the page who fills scratch paper before giving a final answer and transcribes every photo or voice memo into small notebook squares before working on it. The scratch pages are hidden thinking tokens (you still wait and pay for them), capping pages and routing easy questions to a faster desk is a thinking budget with routing, and breaking photos or audio into many notebook squares is multimodal tokenization.

**Where the picture stops**: at self-restraint and boundaries. Unlike a careful human, a reasoning model can overthink simple questions unless capped, and words inside an uploaded screenshot or recording enter the same token stream as typed text, carrying the same prompt-injection risks.

## How it works
### Reasoning models and thinking budgets
Instead of scaling only training size, reasoning models scale **test-time compute**: they are post-trained with reinforcement learning—often using **verifiable rewards (RLVR)** such as math answer checkers and code unit tests—to break hard problems into internal steps, backtrack on mistakes, and verify answers before replying.

```text
user prompt ──► router ─┬─ simple (80%) ──► fast model / low thinking budget ──► answer
                        └─ hard   (20%) ──► reasoning model (capped thinking budget)
                                             ├─ hidden thinking tokens (decoded & billed as output)
                                             └─ final visible answer
```

- **Latency and billing reality**: hidden reasoning tokens are still generated sequentially during decode, occupy KV cache, delay **time to first visible token**, and are **billed as output tokens**.
- **Latency & cost math**: *Assume a model decodes at 50 tokens/s, a visible answer is 200 tokens, and reasoning uses 2,000 hidden thinking tokens.*
  - Without thinking: `200 ÷ 50 = 4 s` total (`200` output tokens).
  - With *2,000* thinking tokens: the user waits `2,000 ÷ 50 = 40 s` before the first visible word appears, total time is `2,200 ÷ 50 = 44 s`, and billed output tokens jump `2,200 ÷ 200 = 11×`.
- **Thinking budgets & routing**: Most providers let you limit thinking per request, either with a **token budget** or with an **effort level**. Names change between model versions ([Gemini 2.5 takes a budget, Gemini 3 takes a level](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/thinking)), so keep this setting in one adapter. *If a lightweight router sends 80% of requests to a 200-token non-reasoning path and 20% to a 2,200-token reasoning path*, average output tokens drop to `0.8 × 200 + 0.2 × 2,200 = 160 + 440 = 600`—cutting output cost by `2,200 ÷ 600 ≈ 3.7×` while keeping high accuracy on hard queries.

### Image input: patches, resolution, and token cost
Vision-language models use a vision encoder (following the Vision Transformer patch design, Dosovitskiy et al., 2020) that splits an image into small pixel patches (e.g., *14 × 14* or *16 × 16*), projects them into embeddings, and merges adjacent patches into visual tokens placed directly into the LLM's context window. High-resolution inputs are often split into multiple tiles plus a low-res overview tile.
- **Image token math**: *Assume a 1,024 × 1,024 image split into 16 × 16 patches (`64 × 64 = 4,096` patches) with 2×2 patch merging (4 patches → 1 visual token).* That yields `4,096 ÷ 4 = 1,024` input tokens per image. Attaching *20* screenshots to one support thread adds `20 × 1,024 = 20,480` input tokens—driving up prefill latency and KV-cache memory even before any text is read.
- **Resolution lever**: use downsampled / low-detail mode for coarse classification or thumbnails; reserve high-resolution tiling for dense OCR, tables, code screenshots, and charts where fine text must be legible.

### Audio input & voice: cascade vs. native multimodal
| Architecture | Pipeline | Pros | Cons |
|---|---|---|---|
| **Cascade** (`ASR → LLM → TTS`) | Speech-to-Text → text LLM → Text-to-Speech (streamed by sentence) | Easy to log, audit, apply text guardrails, and plug into RAG/tools; lower cost | Higher turn-taking latency (*~1–2+ s* with VAD); loses vocal tone, sighs, and smooth barge-in |
| **Native speech-to-speech** | Audio frames tokenized directly into one multimodal model emitting audio tokens | Sub-second latency, preserves emotion/accent, natural mid-sentence interruption | Higher per-minute cost; harder to run synchronous text moderation before audio plays; requires WebRTC/WebSocket streaming |

- **Audio token math**: *At 30 audio tokens/second*, a *10-minute (600 s)* voice session produces `600 × 30 = 18,000` audio tokens. Re-sending raw audio history on every turn grows cost quadratically—summarize or compress older turns into text while keeping only recent audio windows raw.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Complex code debugging, root-cause analysis, math/SQL synthesis | Reasoning model with medium/high thinking budget | Multi-step verification prevents subtle logic bugs; users tolerate *10–30 s* wait |
| High-volume ticket routing or entity extraction | Fast non-reasoning model (or thinking disabled) | Reasoning adds 10× cost and latency with little accuracy gain |
| Invoice/receipt OCR and UI bug triage | Multimodal vision model at high resolution (with structured JSON output) | Reads tables, handwriting, and layout cues that plain OCR pipelines miss |
| Real-time voice support agent | Streaming cascade (for strict compliance/RAG) or native speech-to-speech (for low-latency natural conversation) | Matches latency vs. auditability requirements |

## When not to use it
- Do not enable high thinking budgets on autocomplete, simple FAQ retrieval, or latency-critical (< 500 ms) interactive flows.
- Do not send 4K raw images when a *512 × 512* resize answers the question identically.
- Do not use native audio-to-audio without parallel safety monitoring if regulatory compliance requires blocking forbidden statements *before* the user hears them.
- Do not feed video at full *30 frames/s* when *1 frame/s* (or scene-change keyframes) plus the audio transcript captures the same information at 30× lower token cost.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Higher thinking budget | Stronger multi-step accuracy and self-correction | Higher output bill, longer wait to first visible token, heavier KV-cache hold |
| Adaptive difficulty router | Saves 3×–5× cost by skipping reasoning on easy queries | Extra router hop; misrouting a hard query to the fast model hurts quality |
| High-res image tiling vs. downsampling | Accurate reading of small text, charts, and UI elements | 4×–10× more input tokens and higher TTFT |
| Cascade voice vs. native speech-to-speech | Cheaper, auditable text logs, deterministic tool/safety gates | Extra end-to-end latency and loss of prosody/emotion |
| Streaming thinking summaries vs. silent wait | Keeps users engaged during 20–40 s reasoning turns | Must avoid exposing raw internal policy text or confusing users with abandoned branches |

## What goes wrong
- **Runaway thinking consumes `max_output_tokens`** so the model runs out of budget mid-thought and returns an empty visible answer. Fix: set separate thinking and final-answer budgets (where the API supports it), or reserve explicit headroom in `max_output_tokens` and retry with a tighter prompt on truncation.
- **UI appears frozen for 30+ seconds** during reasoning. Fix: stream progress events or concise reasoning summaries over SSE/WebSocket and set clear client timeouts (not a 10 s default HTTP timeout!).
- **Multi-turn context blowup from images or raw audio**: re-sending 15 screenshots or 10 minutes of raw audio on every turn multiplies input cost quadratically. Fix: store extracted text/summaries for older turns, leverage prompt caching on static media, and drop raw media bytes once processed.
- **Overthinking simple prompts**: reasoning models sometimes second-guess trivial factual questions or ignore strict short-format instructions. Fix: route simple tasks to a non-reasoning model or set reasoning effort to `none`/`low`.
- **Indirect prompt injection hidden inside images or audio** (tiny white-on-white text in a screenshot or spoken instructions in a voicemail). Fix: apply the exact same deterministic tool-permission, approval, and output-sanitization rules as text inputs.

## Interview questions
1. **Why can a reasoning model cost 10× more than a standard model even when the visible answer is only 200 tokens?** Because hidden thinking tokens are generated sequentially during decode and billed as output tokens. Generating *2,000* thinking tokens plus *200* visible tokens bills `2,200` output tokens (`11×`) and holds GPU KV-cache memory for the entire 44-second decode.
2. **How would you design a system that uses reasoning models without blowing latency SLOs or budget?** Place a fast intent/complexity router in front: send routine queries (*~80%*) to a small non-reasoning model, route only hard tasks (*~20%*) to the reasoning model with an explicit `thinking_budget` cap per tier, stream status updates to the client, and fall back gracefully if a turn exceeds its wall-clock SLA.
3. **Why does an image cost hundreds or thousands of tokens, and how do you optimize a document-processing pipeline?** Vision encoders split images into pixel patches (and high-res tiles), each projected into tokens inside the LLM context window. Optimize by resizing images to the minimum legible resolution, routing plain digital PDFs through cheap text extraction instead of vision, and using prompt caching when asking multiple questions about the same page.
4. **Compare a cascade voice pipeline (`ASR → LLM → TTS`) with native speech-to-speech for a banking support line.** Cascade usually adds delay, because three models run one after another (streaming between them helps), and it loses vocal emotion, but gives exact text transcripts, easy RAG/tool integration, and a deterministic text-guardrail gate *before* TTS speaks—making it safer for regulated banking. Native speech-to-speech wins when sub-second conversational feel and barge-in matter most, provided you add parallel audio moderation and strict code-level tool controls.
5. **What happens if a reasoning model hits its output token cap while still thinking, and how should your API handle it?** The response stops with a length/max-tokens finish reason and no final answer (or truncated JSON). Detect the stop reason explicitly, never pass empty/partial output downstream as valid, and either retry with a bounded thinking budget or degrade to a non-reasoning pass with a clear user message.
6. **Can prompt injection happen through an uploaded screenshot or audio clip?** Yes—vision and audio encoders map text inside an image or spoken commands in audio into the same token stream as text instructions. Treat multimodal inputs as untrusted data and enforce permissions, schema checks, and human approvals strictly in code.
7. **How should you handle thinking tokens across turns in a multi-turn chat or tool-use loop?** Follow the provider's rule for that model. Many return a signed or opaque thinking part that you must send back **unchanged**, above all during a tool call, and some reject the request without it. Do not edit it, and do not remove old ones unless the documentation allows it: that can also break the prompt cache.
