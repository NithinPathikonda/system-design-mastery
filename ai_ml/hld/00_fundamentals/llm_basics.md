# LLM Basics for System Design

## In one minute
A large language model predicts the next **token** (a word piece), one at a time. Four things follow, and they drive most design choices: cost grows with tokens, output arrives gradually, the model only knows what is in its training data and your prompt, and the same question can get different answers. At SDE-III scale, serving speed and cost come down to three levers: how many weights run per token (**Mixture-of-Experts**), how many tokens one forward pass verifies (**speculative decoding**), and how much prefix work you avoid repeating (**prompt caching**).

**Picture it**: Think of a speed typist continuing a document one word fragment at a time while able to see only the pages currently spread on their desk: each fragment is a token, the desk space is the context window, the typist's past reading is the training weights, and keeping a shared briefing memo already digested on the desk is prompt caching. Because the typist writes strictly one piece at a time, longer answers take longer and cost more, and anything not on the desk or in memory is simply unknown.

**Where the picture stops**: at judgment. A human typist notices when they are guessing, whereas a standard LLM generates plausible next tokens from statistical patterns—so it can state wrong facts confidently and never checks a live source unless your system gives it one.

## How it works
1. Text is split into tokens. In English, a token is *roughly 4 characters*; other languages and code differ.
2. **Attention** lets each token look at earlier tokens. This makes long prompts expensive.
3. **Prefill** reads the whole prompt at once (compute-bound); **decode** then produces output token by token (memory-bandwidth bound, because the GPU reads the model weights for every single generated token). Prefill decides time to first token (TTFT); decode decides tokens per second after it.
4. A **KV cache** keeps each token's attention keys and values so they are not recomputed. Modern models use Grouped-Query Attention (GQA) to share KV heads across query heads and shrink this cache.
5. **Sampling** picks the next token. Temperature near 0 picks the likeliest ones; higher values vary more. Top-p limits the choice to the most likely tokens whose probabilities add up to p.

**KV cache size** = layers × 2 × KV heads × head size × bytes × tokens.
*For 32 layers, 8 KV heads, head size 128, 2-byte numbers*: `32 × 2 × 8 × 128 × 2 = 131,072 bytes` (128 KiB) per token, so an 8,192-token conversation needs `131,072 × 8,192 = 1,073,741,824 bytes` = **1 GiB** of GPU memory. This limits how many users one GPU serves.

The **context window** is the largest number of tokens (prompt plus output) a model can handle.

### Mixture-of-Experts (MoE)
In a **dense** model, every parameter runs on every token. In a **Mixture-of-Experts** model, each feed-forward layer is split into several smaller sub-networks (**experts**), and a lightweight **router** picks only the top *k* experts (for example, *2 of 8*) for each token.
- **Compute drops, memory stays high**: *Assume a 64B-parameter MoE model in 2-byte weights (bf16) that activates 16B parameters per token.* All experts must stay loaded in GPU memory (`64B × 2 B = 128 GB`), so it needs roughly the same GPU count as a 64B dense model, while doing `64 ÷ 16 = 4×` less compute per token.
- **Serving bottleneck**: when experts are sharded across GPUs (expert parallelism), tokens must be sent over the interconnect (all-to-all communication) to the GPU holding their chosen expert, and unbalanced routing can create hot experts.

### Speculative decoding
Because decode is memory-bandwidth bound at low batch sizes, scoring *k* candidate tokens in one parallel pass takes almost the same wall time as generating 1 token.
```text
draft model (tiny)  ──► guesses k tokens: [t1, t2, t3, t4]
target model (big)  ──► scores all 4 in one parallel pass
rejection sampling  ──► accepts longest matching prefix + 1 corrected token
```
- **Exact quality**: the rejection-sampling step (Leviathan et al., 2023) guarantees the output follows the **exact same probability distribution** as the target model alone—zero quality degradation.
- **When it speeds up**: high draft acceptance rate (code completion, structured JSON, summarization, low temperature) and spare GPU compute (small-to-medium batches). When large batches already saturate GPU compute, verifying extra draft tokens slows down rather than speeds up.

### Prompt caching (prefix KV-cache reuse)
Many apps resend the same long system prompt, tool definitions, or reference document on every turn. **Prompt caching** stores the prefill **KV tensors** for a reusable leading prefix so later requests skip prefill on those tokens—cutting both TTFT and input token cost (API providers such as OpenAI and Anthropic, as well as self-hosted engines like vLLM Automatic Prefix Caching and SGLang RadixAttention, all rely on this prefix-matching mechanism).
- **Strict prefix match**: caching works only from token 0 up to the first changed token. Putting a timestamp, request ID, or user name at the top of the system prompt breaks the cache for every request.
- **Prompt layout rule**: place **immutable content first** (system instructions → tool schemas → shared documents) and **dynamic content last** (conversation history → current user turn).
- **Routing when self-hosting**: a plain round-robin load balancer scatters identical prefixes across GPUs, ruining cache hits. Use prefix-aware routing so requests sharing a prefix land on the same replica.

## Use cases
| Task | Why an LLM fits |
|---|---|
| Summarising tickets | Free text in, free text out |
| Pulling fields from documents | Handles many layouts; ask for a fixed JSON shape and validate it |
| Support chat over company documents | Combined with retrieval and prompt caching on shared policy text |
| Writing and explaining code | Strong patterns in training data; high acceptance rate for speculative decoding |
| Multi-turn agent with large tool schemas | Prompt caching avoids re-prefilling thousands of tool tokens every step |

## When not to use it
- Exact arithmetic or lookups: call a calculator or database.
- A small classifier or rules solve it: cheaper, faster, repeatable.
- Wrong answers cause harm and nobody checks them.
- Speculative decoding on already compute-saturated high-batch offline jobs: extra verification compute hurts total throughput.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Larger dense model | Better on hard tasks | Slower and more expensive per token |
| MoE over dense (same active params) | More model capacity at similar compute per token | Much higher GPU memory and cross-GPU routing overhead |
| Speculative decoding | Lower decode latency with identical output distribution | Extra memory for draft model; less gain at high batch sizes or high temperature |
| Prompt caching | Lower TTFT and lower input cost on repeated prefixes | Strict prefix ordering; cache TTLs and provider write fees (if any) require sufficient reuse |
| Longer context | More information | More KV cache memory, cost and latency; key facts in the middle can be missed |
| Low temperature | More repeatable | Less varied; still not guaranteed identical |
| Smaller number format (quantization) | Less memory, faster decode | Some quality loss; measure it on your eval set |

## What goes wrong
- **Hallucination**: confident and false. Fix: supply sources, require citations, let it say "I don't know", and check.
- **Broken output format**. Fix: structured output features, validation, one repair retry.
- **Silent truncation** when the prompt is too long. Fix: count tokens and decide what to drop.
- **Zero prompt cache hits** because a timestamp or per-user value sits at the start of the system prompt, or requests bounce across stateless replicas. Fix: put static prefix first, dynamic text last, and use prefix-aware routing when self-hosting.
- **MoE runs out of GPU memory** despite low active parameter count. Fix: size VRAM for *total* parameters plus KV cache, not active parameters.
- **Behaviour changes** after a model upgrade. Fix: pin versions and run an evaluation set first.

## Interview questions
1. **Why is output often priced higher than input?** Input (prefill) is processed in parallel and is compute-bound; output (decode) generates one token per forward pass, reading weights from memory each step and holding KV cache longer.
2. **What limits concurrent users on a GPU?** Memory for total weights plus KV cache across active sequences, and memory bandwidth / compute for decoding.
3. **How does MoE change serving capacity planning compared to a dense model?** You still pay GPU memory for *all* parameters (plus inter-GPU bandwidth for expert routing), but compute per token scales with *active* parameters—giving higher throughput per watt once weights fit in VRAM.
4. **Why doesn't speculative decoding hurt output quality?** The target model verifies the draft tokens in parallel and uses rejection sampling so the final token distribution matches sampling from the target model directly.
5. **How do you maximize prompt cache hit rates in a multi-turn agent?** Keep system prompt, tool definitions, and static context byte-identical at the start of the prompt; append changing timestamps, user metadata, and turns at the end; avoid mutating earlier messages.
6. **Does temperature 0 make answers identical?** Usually close, but floating-point non-associativity across dynamic batching, parallel GPU kernels, MoE routing ties, and provider updates can still cause small variations.
7. **How do you cut time to first token?** Shorter prompts, prompt caching on stable prefixes, prefix-aware routing, and disaggregated prefill/decode pools so long prefills do not stall active decodes.
8. **RAG or fine-tuning for new company facts?** RAG: facts change and need sources. Fine-tuning teaches style and behaviour better than facts.
