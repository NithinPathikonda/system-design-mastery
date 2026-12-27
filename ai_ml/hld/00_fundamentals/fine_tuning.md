# Prompting, RAG and Fine-Tuning

## In one minute
Try in this order: **better prompt → give it the information (RAG) → fine-tune**. Fine-tuning changes how the model behaves (style, format, domain patterns, refusal boundaries); RAG changes what facts it can read. Once you do fine-tune, SDE-III interviews focus on choosing the right lever: **LoRA / QLoRA** for cheap adaptation, **distillation** for small fast serving models, and **DPO / RLHF** when "which answer is better" matters more than imitating one reference text.

**Picture it**: Think of onboarding a well-read generalist at a law firm: giving them instructions for one task is **prompting**, giving them the filing cabinet to look up current facts is **RAG**, and drilling them on house style is **fine-tuning**. Training only one small extra habit, while everything they already know stays untouched, is **LoRA**, having a fast junior imitate a senior partner's verified drafts is **distillation**, and comparing "better" versus "worse" sample drafts is **preference tuning (DPO/RLHF)**.

**Where the picture stops**: at memory. A human does not forget general skills when learning legal formatting, whereas fine-tuning on narrow data can erode broad capabilities (catastrophic forgetting), and facts baked into weights go stale and cannot be deleted as easily as removing a file from RAG.

## How it works
| Method | Training input | What it changes | Best fit |
|---|---|---|---|
| Few-shot prompt | Examples in the prompt | Nothing in weights | Fast iteration, low volume |
| Supervised fine-tuning (SFT) | `(prompt, ideal_output)` | Teaches format, tone, task skill | First stage of any fine-tune |
| LoRA / QLoRA | Same as SFT/DPO | Small adapter matrices; base stays frozen | Most team fine-tunes and multi-tenant serving |
| Distillation | `(prompt, verified teacher output)` or teacher logits | Compresses a large teacher's skill into a small student | Cutting latency and unit cost at high QPS |
| DPO (preference tuning) | `(prompt, chosen, rejected)` pairs | Pushes probability toward preferred outputs without an RL loop | Tone, safety, conciseness, reducing common bad habits |
| RLHF / PPO (preference tuning) | Preference pairs → reward model → online RL | Optimizes policy online against a reward model + KL penalty | Large labs, online exploration, or verifiable rewards |

**Pipeline**: collect data → remove duplicates and private data → split train and test (by user/doc/time) → train → evaluate on both task metrics and general capabilities → shadow/canary release → monitor.

### LoRA and QLoRA in detail
- **Low-Rank Adaptation (Hu et al., 2021)**: freezes each pretrained weight matrix $W_0 \in \mathbb{R}^{d \times k}$ and learns a low-rank update $\Delta W = \frac{\alpha}{r} B A$, where $A \in \mathbb{R}^{r \times k}$ (random Gaussian init) and $B \in \mathbb{R}^{d \times r}$ (initialized to 0 so $\Delta W = 0$ at step 0).
  - **Rank $r$** (commonly *8 to 64*) sets adapter capacity; **scaling $\alpha / r$** keeps update size steady when changing $r$.
  - **Parameter math**: *for one 4,096 × 4,096 linear layer*, full fine-tuning updates `4,096 × 4,096 = 16,777,216` weights (~16.8M). Rank *r = 16* LoRA trains only `(4,096 × 16) + (16 × 4,096) = 131,072` weights—`16,777,216 ÷ 131,072 = 128×` fewer trainable parameters (and `128×` less optimizer state).
  - **Target modules**: Hu et al. (2021) adapted attention query/value projections; the QLoRA study (Dettmers et al., 2023) found adapting **all linear layers** (attention + MLP) is needed to match full fine-tuning quality.
  - **Serving options**: merge $W_0 + \frac{\alpha}{r} B A$ offline for **zero extra inference latency**, or keep adapters unmerged so one frozen base model serves many tenant adapters concurrently (e.g., S-LoRA / vLLM multi-LoRA).
- **QLoRA (Dettmers et al., 2023)**: stores the frozen base in **4-bit NormalFloat (NF4)**, applies **double quantization** (quantizing the block scaling constants too, cutting overhead from 0.5 to ~0.127 bits/param), and uses **paged optimizers** (offloading spikes to CPU RAM) while training LoRA adapters in bf16.
  - **Memory math**: *for a 70B model*, bf16 weights alone take `70B × 2 B = 140 GB` (and full AdamW mixed-precision training takes ~`16 B/param × 70B = 1,120 GB`). In 4-bit QLoRA, frozen weights take `70B × 0.5 B = 35 GB`—fitting fine-tuning onto a single 48 GB GPU.

### Distillation
When a frontier model solves your task accurately but is too slow or expensive at production volume, **distillation** transfers its task-specific ability into a much smaller student model (e.g., 7B–14B):
- **Response (black-box) distillation**: run the teacher on real production prompts, **filter or verify** outputs (unit tests, JSON schema checks, or rubric grading so student does not imitate teacher errors), then run SFT/LoRA on the student.
- **Logit (white-box) distillation**: when you control teacher weights, train the student to match the teacher's token probability distribution (KL divergence), preserving richer runner-up token information than hard text alone.
- **Licensing check**: always verify a provider's terms of service before using its API outputs to train another model.

### Preference tuning: RLHF vs. DPO
SFT teaches a model *what good looks like*, but cross-entropy penalizes every token mismatch equally—it struggles with subtle preferences ("be concise", "do not hallucinate when context is empty", "refuse politely").
- **RLHF with PPO (Ouyang et al., 2022)**: (1) start from an SFT model, (2) train a **Reward Model** on `(prompt, chosen, rejected)` pairs, (3) run PPO online to maximize reward while adding a **KL divergence penalty** to stay near the SFT reference policy (blocking reward hacking). Powerful for online exploration, but hard to tune and memory-heavy (policy, reference, reward, and critic models).
- **DPO (Rafailov et al., 2023)**: derives a closed-form mapping between reward and optimal policy under the same KL-constrained objective, removing the separate reward model and RL loop. It optimizes directly on `(prompt, chosen, rejected)` pairs with a supervised classification-style loss (only policy + frozen reference model). Much simpler and stabler than PPO, though strictly offline—if the policy drifts away from the collected pairs, you need fresh on-policy pairs (iterative DPO).

## Use cases
| Case | Choice | Why |
|---|---|---|
| Always output strict domain JSON at 500 QPS | SFT + LoRA (or distillation to a small model) | Behaviour and latency/cost, not changing facts |
| Answer from changing company policies | RAG | Update documents in minutes, not model weights |
| 50 enterprise tenants needing custom tone | Unmerged LoRA adapters on one shared base | One base GPU pool instead of 50 separate deployments |
| Model is accurate but too verbose or overly compliant | DPO on `(chosen, rejected)` pairs | Directly teaches preference boundaries without full RLHF |
| Complex code/math tasks with automated test verifiers | RL with verifiable rewards (or PPO/GRPO) | Online rollouts checked by exact compilers/tests beat static pairs |
| Ten edge cases in a low-volume internal tool | Few-shot prompt | Not worth a training and serving pipeline |

## When not to use it
- You have no evaluation set: you cannot tell whether fine-tuning helped or hurt.
- You have little or noisy data: garbage labels teach confident mistakes.
- Facts change often, or answers must cite live sources (use RAG instead).
- You try DPO or RLHF before SFT: preference tuning needs a base that already produces decent candidate answers.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| LoRA over full fine-tuning | Tiny checkpoints, less GPU memory, less catastrophic forgetting | Less capacity for huge domain shifts (new languages or codebases) |
| QLoRA over bf16 LoRA | Fits large base models on a single GPU | Slower training step (dequantize on the fly); minor quantization noise |
| Merged LoRA vs. unmerged multi-LoRA | Zero inference overhead when merged | One model copy per tenant vs. small per-token adapter overhead when shared |
| Distillation over calling the teacher | Much lower latency and unit cost at high QPS | Narrower student; must re-distill when requirements shift |
| DPO over RLHF (PPO) | No reward model, simpler and stabler training | Offline data only; sensitive to out-of-distribution preference pairs |
| Own fine-tuned model vs. hosted API | Control, privacy, lower cost at high volume | You own GPU serving, autoscaling, monitoring, and retraining |

## What goes wrong
- **Test examples copied into training** make offline scores look great while production fails. Fix: deduplicate (exact + near-duplicate) across train/eval splits and split by user or document.
- **Catastrophic forgetting**: task accuracy rises while instruction following or safety regresses. Fix: mix in a slice of general/safety data and run a general capability suite before shipping.
- **Reward hacking (RLHF) or verbosity drift (DPO)**: the model exploits quirks of the reward model or preference pairs (e.g., writing overly long answers). Fix: tune the KL penalty / $\beta$, check length distributions, and inspect worst-case outputs.
- **Distilling unverified teacher errors**: the student faithfully copies teacher hallucinations. Fix: filter teacher traces with rule checks, compilers, or human review before training.
- **Private data memorized** from raw logs. Fix: scrub PII before building the training dataset.
- **Base model retired** by the provider. Fix: version raw datasets, cleaning scripts, and eval suites so you can retrain on a newer base quickly.

## Interview questions
1. **When does fine-tuning beat a long prompt or RAG?** When the requirement is stable *behaviour* (format, tone, tool-use style, compact domain reasoning) at high volume where repeating thousands of prompt tokens costs too much or adds too much latency—not when you need fresh facts.
2. **Walk through how LoRA works and why $B$ is initialized to zero.** LoRA freezes $W_0$ and learns $\Delta W = (\alpha / r) B A$ with rank $r \ll \min(d, k)$. Initializing $B = 0$ (and $A$ random) ensures $\Delta W = 0$ at step 0 so training starts smoothly from the exact pretrained model without an initial loss spike.
3. **Why does QLoRA fit a 70B model on one 48 GB GPU while full fine-tuning needs over 1 TB?** Full bf16 AdamW training stores bf16 weights (2 B), bf16 gradients (2 B), an fp32 master copy of the weights (4 B) and two fp32 optimizer moments (8 B): 16 B/param → 1,120 GB. QLoRA freezes the base in 4-bit NF4 (0.5 B/param → 35 GB), double-quantizes the scaling constants, and only holds gradients and optimizer state for the tiny LoRA adapters.
4. **When would you choose DPO over RLHF (PPO), and when would you still need online RL?** Use DPO for most product alignment (tone, conciseness, refusal style) when you have clean static `(chosen, rejected)` pairs and want stable, low-infra training. Choose online RL (PPO/GRPO) when you have an automated verifier (code tests, math checkers) or need the model to explore beyond static demonstrations.
5. **How would you design a distillation pipeline safely?** Sample real production prompts (scrubbed of PII), generate teacher responses, filter out wrong outputs with deterministic checks or a calibrated judge, train a small student with LoRA/SFT, evaluate on a held-out golden set (including edge cases and latency), and shadow-test before migrating traffic.
6. **How do you serve 50 fine-tuned customer models without paying for 50 GPU clusters?** Train one LoRA adapter per customer on the same frozen base model, keep adapters in CPU/GPU memory, and use a multi-LoRA serving engine that batches requests across customers while applying each request's small adapter weights dynamically.
7. **How do you roll back a fine-tuned model safely?** Version the base model ID, adapter weights, training dataset snapshot, and prompt template together in a model registry; switch the serving alias pointer back to the previous immutable version.
