# LLM Basics for System Design

## In one minute
A large language model predicts the next **token** (a word piece), one at a time. Four things follow, and they drive most design choices: cost grows with tokens, output arrives gradually, the model only knows what is in its training data and your prompt, and the same question can get different answers.

## How it works
1. Text is split into tokens. In English, a token is *roughly 4 characters*; other languages and code differ.
2. **Attention** lets each token look at earlier tokens. This makes long prompts expensive.
3. **Prefill** reads the whole prompt at once; **decode** then produces output token by token. Prefill decides time to the first token, decode decides the speed after it.
4. A **KV cache** keeps each token's attention keys and values so they are not recomputed.
5. **Sampling** picks the next token. Temperature near 0 picks the likeliest ones; higher values vary more. Top-p limits the choice to the most likely tokens whose probabilities add up to p.

**KV cache size** = layers × 2 × KV heads × head size × bytes × tokens.
*For 32 layers, 8 KV heads, head size 128, 2-byte numbers*: 131,072 bytes per token, so an 8,192-token conversation needs 1 GiB of GPU memory. This limits how many users one GPU serves.

The **context window** is the largest number of tokens (prompt plus output) a model can handle.

## Use cases
| Task | Why an LLM fits |
|---|---|
| Summarising tickets | Free text in, free text out |
| Pulling fields from documents | Handles many layouts; ask for a fixed JSON shape and validate it |
| Support chat over company documents | Combined with retrieval |
| Writing and explaining code | Strong patterns in training data |

## When not to use it
- Exact arithmetic or lookups: call a calculator or database.
- A small classifier or rules solve it: cheaper, faster, repeatable.
- Wrong answers cause harm and nobody checks them.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Larger model | Better on hard tasks | Slower and more expensive |
| Longer context | More information | More cost and latency; key facts can be missed |
| Low temperature | More repeatable | Less varied; still not guaranteed identical |
| Smaller number format (quantization) | Less memory, faster | Some quality loss; measure it |

## What goes wrong
- **Hallucination**: confident and false. Fix: supply sources, require citations, let it say "I don't know", and check.
- **Broken output format**. Fix: structured output features, validation, one repair retry.
- **Silent truncation** when the prompt is too long. Fix: count tokens and decide what to drop.
- **Behaviour changes** after a model upgrade. Fix: pin versions and run an evaluation set first.

## Interview questions
1. **Why is output often priced higher than input?** Input is processed in parallel; output is produced one step at a time.
2. **What limits concurrent users on a GPU?** Memory for weights plus KV cache, and compute for decoding.
3. **How do you cut time to first token?** Shorter prompts, reuse of a cached prompt prefix, and separate handling of long prefills.
4. **Does temperature 0 make answers identical?** Usually close, but parallel hardware and provider changes can still vary results.
5. **RAG or fine-tuning for new company facts?** RAG: facts change and need sources. Fine-tuning teaches style and behaviour better than facts.
6. **How do you control cost?** Smaller model for easy requests, caching, shorter prompts, output limits, per-user budgets.
