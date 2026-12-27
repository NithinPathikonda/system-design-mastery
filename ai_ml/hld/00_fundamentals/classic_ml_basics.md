# Classic ML Basics: Data, Models and Mistakes

## In one minute
Most ML in products still predicts a number or a category from **rows of data**, not text. Interviewers check that you can turn a business problem into a prediction, split data honestly, pick a sensible model, spot overfitting, and choose a threshold that fits the business. Always start with a simple baseline.

**Picture it**: Think of a produce-market buyer predicting how many crates of strawberries a shop will sell tomorrow from a ledger of past days: each day is a row, temperature and day of the week are features, crates sold is the label, and guessing last week's daily average is the simple baseline. Writing rules so specific they memorize each past date's quirks looks perfect on the old ledger and fails next week (overfitting), which is why you hold out newer days as a test set.

**Where the picture stops**: at common sense. A human buyer notices a sudden road closure or weighs spoiled crates against running out, whereas a tabular model cannot spot future data leaking into a column, shifting customer habits, or asymmetric mistake costs unless you design the split and threshold for them.

## How it works
1. **Define the prediction.** "Reduce fraud" becomes "at payment time, how likely is this payment to be reported as fraud within 60 days?" State the moment of prediction, the label and the time window.
2. **Set a baseline**: a rule, the average, or the most common answer. A model must beat it.
3. **Split the data** into three parts:

| Part | Used for |
|---|---|
| Training | Learning the model |
| Validation | Choosing settings, features and the threshold |
| Test | One final, honest measurement |

If the model predicts the future, split by **time**. If one user has many rows, keep all of that user's rows in one part when you want to know how it does on new users.

4. **Build features**: counts over time windows, ratios, categories, missing-value flags. Fit scaling and filling values on training data only.
5. **Train, look at errors by group, repeat.** Open the test set once, at the end.

**Bias and variance**

| Sign | Meaning | Try |
|---|---|---|
| Poor on training and validation | Underfitting (high bias) | Better features, a stronger model, less regularization |
| Good on training, poor on validation | Overfitting (high variance) | More data, simpler model, more regularization, early stopping |
| Good on both, poor in production | Leakage, skew or changed data | Check each feature's time and how it is computed |

**Regularization** adds a penalty for large weights. L1 can push weights to exactly zero, so it drops features. L2 shrinks weights but rarely makes them zero.

**Worked example**: 10,000 payments, 100 are fraud. The model flags 160, and 80 of those are fraud.
- Precision = 80 ÷ 160 = 50%. Recall = 80 ÷ 100 = 80%.
- False alarms = 80 of 9,900 good payments, about 0.8%.
- Accuracy = (80 + 9,820) ÷ 10,000 = 99%. A model that flags **nothing** also scores 99%, so accuracy is useless here.

**Choosing the threshold**: with well-calibrated probabilities, act when `p × cost of a miss > (1 − p) × cost of a false alarm`. *If a miss costs 95 and a false alarm costs 5*, act when p is above 5 ÷ (5 + 95) = 0.05.

## Use cases
| Case | Reasonable first choice | Why |
|---|---|---|
| Credit risk with explanations | Logistic regression | Each feature's effect is visible |
| Fraud, churn or delivery time from table data | Gradient-boosted trees | Handle mixed features and interactions with little preparation |
| Images, audio, free text | Pretrained neural network, then fine-tune | Learns useful features from raw input |
| Customer groups without labels | k-means clustering | A quick first look; a person must judge the groups |
| Sales per shop per day | "Same day last week" baseline, then trees or a time-series model | Shows whether the complex model adds anything |

## When not to use it
- A clear rule solves the problem: write the rule.
- There are no labels and no realistic way to get them.
- Nobody will act differently because of the prediction.
- Mistakes are unacceptable and no one can review them.

## Trade-offs
| Model | Strength | Weakness |
|---|---|---|
| Linear or logistic regression | Fast, easy to explain | Misses interactions unless you add them |
| Single decision tree | Easy to read | Overfits easily |
| Random forest: many separate trees, averaged | Hard to misuse; lowers variance | Larger and slower than one tree |
| Gradient boosting: each tree corrects earlier ones | Often strong on table data | More settings; can overfit |
| Neural network | Raw text, images, very large data | Needs more data, compute and care |

## What goes wrong
- **A feature that knows the answer**, such as "account closed by fraud team". Fix: for every feature, ask whether its value existed at prediction time.
- **Random split on time data**: the model learns from the future and looks better than it is. Fix: train on the past and test on later data.
- **Tuning on the test set** until the score is good. Fix: use validation or cross-validation, and keep the test set closed.
- **Few positives**. Fix: use class weights or resample the training part only; keep validation and test at the real ratio. Resampling and weighting change the predicted probabilities, so recalibrate.
- **Correlation taken as cause**: users who contact support leave more often, but hiding support will not keep them. Fix: run an experiment before acting.

## Interview questions
1. **Your model scores 99% accuracy. Is it good?** Not enough information. Ask for the base rate, then precision and recall. With 1% positives, predicting "no" every time also gives 99%.
2. **Training error is low and validation error is high. What now?** It overfits. Check the split for leakage and mismatched data, then try more data, fewer features, stronger regularization or early stopping.
3. **Random forest or gradient boosting?** Forest: independent trees, little tuning, a good baseline. Boosting: trees built one after another, often more accurate, needs careful tuning.
4. **When is cross-validation useful?** With little data: train k times, each time holding out a different part, and average. For time data, always validate on a later period than you train on.
5. **How do you handle missing values?** First ask why they are missing. Fill with a value learned from training data and add an "is missing" flag, or use a model that supports missing values.
6. **ROC-AUC or PR-AUC when 0.1% are positive?** Look at PR-AUC, because ROC-AUC can look strong while most alerts are false. Then report recall at the precision the business needs.
7. **Logistic regression is 1% worse than a neural network. Which do you ship?** Decide what 1% is worth. Then weigh latency, explanations, maintenance and how fast you can retrain. The simple model often wins as version one.

Next: [evaluation](./evaluation.md), [MLOps](./mlops_and_monitoring.md), [fraud detection design](../05_fraud_detection/design.md).
