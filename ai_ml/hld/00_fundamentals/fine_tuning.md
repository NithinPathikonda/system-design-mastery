# Prompting, RAG and Fine-Tuning

## In one minute
Try in this order: **better prompt → give it the information (RAG) → fine-tune**. Fine-tuning changes the model's behaviour; RAG changes what it can read.

## How it works
| Method | What it does |
|---|---|
| Few-shot prompt | Show examples in the prompt |
| Supervised fine-tuning | Train on input → ideal output pairs |
| LoRA | Train small added matrices; the base stays frozen |
| QLoRA | LoRA on a 4-bit base, to save memory |
| Preference training (DPO) | Learn from "answer A is better than B" |
| Distillation | A small model learns from a large one's outputs |

**Pipeline**: collect data → remove duplicates and private data → split train and test → train → evaluate against the current model → release gradually → monitor.

## Use cases
| Case | Choice | Why |
|---|---|---|
| Always answer in a company tone and format | Fine-tune | Behaviour, not facts |
| Answer from changing policies | RAG | Update documents, not the model |
| Cheap, fast classifier at high volume | Fine-tune a small model | Lower cost per call |
| Ten special cases | Prompt examples | Not worth training |

## When not to use it
- You have no evaluation set: you cannot tell whether it helped.
- You have little or poor data.
- Facts change often, or answers need sources.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| LoRA over full training | Cheap, small files, easy to swap | May learn less |
| More training passes | Fits examples better | Overfitting |
| Own fine-tuned model | Control and lower unit cost | You must serve, monitor and redo it |

## What goes wrong
- **Test examples copied into training** make scores look great. Fix: deduplicate across splits.
- **Forgetting** skills the base had. Fix: evaluate general tasks too.
- **Private data memorized**. Fix: remove it before training.
- **Base model retired** by the provider. Fix: keep data and evaluation to retrain.

## Interview questions
1. **When does fine-tuning beat a long prompt?** Stable behaviour at high volume, where a long prompt costs too much.
2. **What does LoRA train?** Two small low-rank matrices added to chosen weights.
3. **How much data?** It depends; start small, plot quality against data size, add where it fails.
4. **How do you roll back?** Version the base, adapter and data together; switch the pointer.
5. **Why does it hallucinate after fine-tuning on facts?** It learns the style of answering confidently more easily than the facts.
6. **How do you compare two models?** Same evaluation set, critical cases, cost and latency, then an A/B test.
