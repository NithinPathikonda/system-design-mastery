# System Design: Real-Time Payment Fraud Detection
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Approve, decline or challenge each card payment within 100 ms."

## Try it first (45 min)
1. The model service times out on a $5 payment and on a $5,000 one. What do you do?
2. You never learn whether a declined payment was fraud. How do you train?
3. Fraudsters adapt in days. How fast can you respond?
4. How do you explain a decline?

## Starting numbers
- 10k transactions/s at peak, ~0.1% fraud
- Chargeback labels arrive 30 to 90 days later

## Deep dives `design.md` must cover
- Streaming velocity features (such as spend per card in 5 minutes) and hot keys
- Rules plus model, and why both
- Extreme class imbalance: PR-AUC, and choosing a threshold from the cost of each error
- Delayed labels, and selection bias because declined payments never get a label
- Graph signals: shared devices and addresses
- Fail open or fail closed, by amount

## Solution
Compare your design with [design.md](./design.md). Related LLD: [Feature Store](../../lld/04_feature_store/README.md), [Model Registry & Canary](../../lld/06_model_registry/README.md).
