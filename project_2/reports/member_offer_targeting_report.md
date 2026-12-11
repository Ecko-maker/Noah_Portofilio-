# Member Offer Targeting: Who Will Say Yes?

## Executive summary

* **The goal** is to rank members for an offer so outreach goes to those most likely to respond. The data are 41,188 phone calls from a bank's term-deposit campaigns (May 2008–Nov 2010), with an overall yes rate of 11.3%.
* **Leakage was caught first**: call duration alone yields AUC 0.818, but it is only known *after* a call ends, so it was removed before modelling.
* **Validation is out-of-time**: the training period has a 6.4% yes rate, the later test period 30.8% — the economy shifted, and only a time-based split mimics scoring future campaigns.
* **Logistic regression wins on the later period** (ROC AUC 0.748, PR AUC 0.527 vs a 0.308 random base rate); gradient boosting degrades to 0.631 / 0.426 because tree models cannot extrapolate to economic conditions they never saw.
* **The contact plan is concrete**: the top decile has a 57% yes rate (1.85× lift), and at $5 per contact and $30 per yes the most profitable plan contacts the top 60% for about $40,500 of profit.
* **A model is not proof of impact**: detecting a 10%→12% yes-rate lift from the campaign itself needs about 3,835 members per group in a randomized holdout.

## Data and the leakage check

The dataset is the public UCI *Bank Marketing* data (a Portuguese bank, 2014 release), not credit-union data — findings should be read as a method demonstration. Before modelling, every column was tested with one question: *would I know this at the moment I make the decision?* Call duration fails — it is recorded only after the call, and a quick logistic model on duration alone reaches AUC 0.818 — so it was dropped. A model with the answer key in hand looks strong and is useless for deciding whom to call.

## Who says yes

Three patterns stand out before any model. Members whose previous campaign contact succeeded say yes about 64% of the time, versus roughly 10% with no prior contact. Cellular contacts convert about three times better than landline (about 15% vs 5%). And the response is U-shaped in age: highest among the youngest (about 21%) and especially the 65+ band (about 47%), lowest in the middle-aged bands.

The strongest macro signal is the interest rate: the yes rate falls steeply as the 3-month Euribor rate rises, from over 50% at the lowest rates to under 25% above 4%. Because rates trended over the sample years, a random split would let the model peek at the future economic regime.

## Out-of-time validation

Rows are in time order, so the model trains on the first 80% of campaigns and tests on the last 20% — as if it were built and then deployed on the next campaigns. The train and test yes rates (6.4% vs 30.8%) confirm the economy shifted between the two periods, which is exactly the condition production scoring will face.

On that later period, logistic regression reaches ROC AUC 0.748 and PR AUC 0.527, against a random-model PR AUC of 0.308 (the test base rate). With roughly a third of test members saying yes, accuracy is uninformative; ranking quality (ROC AUC) and top-of-list purity (PR AUC) are the metrics that matter.

Optimization uses chronological cross-validation only within the training period to tune regularization and class weighting. The selected `C = 1.0` and unweighted logistic loss preserve the reported out-of-time metrics; no test data enters the search.

## Model comparison: complexity is not free

Gradient boosting, usually the stronger learner, does *worse* out-of-time: ROC AUC 0.631 and PR AUC 0.426, versus 0.748 and 0.527 for logistic regression.

The likely reason is extrapolation: the test period contains interest-rate and economic values outside the training range, and tree models cannot extend a trend beyond the data they saw, while the linear model does so smoothly. Even where boosting wins modestly, logistic regression is the practical first ship — easier to explain, monitor, and approve in a regulated institution.

## What drives a yes (odds ratios)

A statsmodels logistic fit on the training period makes the drivers speakable to a business partner. A prior campaign success multiplies the odds of a yes by about 9.0 (95% CI 6.2–13.0); a prior nonexistent outcome by about 2.4. Telephone contact multiplies the odds by 0.75 versus cellular, and each additional call within the same campaign multiplies the odds by 0.97 — repeated calls have diminishing returns. Each point of Euribor multiplies the odds by 0.87, so low-rate periods are worth waiting for; age is not significant once these are controlled.

## Targeting: lift and gains

Scoring the test period and sorting by predicted probability gives the contact list. The top decile converts at 57% (lift 1.85× the 31% base rate), the second at 62% (2.00×), and the top two deciles together capture 38.6% of all yes responses. Beyond the sixth decile the model underperforms random ordering.

## What the contact plan is worth

With stated assumptions ($5 per contact, $30 per new account), the break-even yes rate is 16.7%: deciles above it make money, deciles below lose it. The cumulative profit peaks at the top 60% of members, at about $40,505 on the test period.

The plan's width moves with the value assumption, not with the model: at $80 per yes the break-even drops to 6.2% and the optimal plan widens to the full list ($162,010 profit); at $15 it rises to 33.3% and narrows to the top 40% ($8,495). The ranking never changes — only the cut-line does — which is why the dollar assumptions deserve as much scrutiny as the model.

## How not to overstate the model: two checks

**Random split flatters the model.** With a random (stratified) split, logistic regression scores ROC AUC 0.788 — higher than the out-of-time 0.748 — but its PR AUC falls to 0.439 versus 0.527. The random split mixes rows from the shifted-economy period into training, so the test set is no longer out-of-time. Production scores members from the future, so the time-split numbers are the honest estimate, and the gap between the two is an estimate of degradation as the economy moves.

**Calibration drifts with the economy.** Re-fitting the calibrator on the most recent 10% of training data pulls the predicted probabilities back toward observed frequencies in the current regime, but on this test period it did not improve overall scoring: Brier worsened slightly (0.1905 → 0.2131) and ROC AUC fell to 0.641. The practical takeaway stands: before using raw probabilities for budget math, check calibration on recent data — ranking and probability accuracy are different properties.

## Campaign effectiveness: a model is not proof

The model predicts who says yes *when called*; it cannot prove the call caused the yes, because some members would have opened an account anyway. Measuring the campaign itself requires a randomized control group that is not contacted. With baseline assumptions of a 10% yes rate without the campaign and 12% with it, about 3,835 members per group are needed to detect the difference with 80% power at a 5% significance level.

## Automation pipeline

Like the card-balance forecast, this analysis is wired to run on a schedule: a job reruns the notebook end to end on the 10th of each month at 10:00 Eastern. A cell added after the gains analysis publishes the model outputs as two Delta tables — `workspace.default.nfcu1_decile_gains`, one row per score decile with the yes rate, lift, cumulative share of all yes responses and decile profits under the stated cost/value assumptions, and `workspace.default.nfcu1_model_metrics`, the out-of-time ROC and PR AUC for both models — overwriting the previous run's values each time.

Each run also upserts both models' out-of-time ROC and PR AUC, training/test row counts, and test base rate into the append-only `workspace.default.nfcu1_accuracy_history` table. Same-day reruns replace that day's snapshot instead of duplicating it, so later months build a drift-monitoring series. The "Member Targeting Overview" dashboard reads the two output tables and this history directly (the response-pattern charts come live from the marketing CSV); its accuracy trend and history widgets therefore refresh automatically. To score a newer extract of the data, replace the CSV; the next scheduled run retrains and republishes. The chain has been verified end to end: a manual run republished ten deciles and both model scores matching the numbers above, plus the first accuracy-history snapshot. Failure notifications email the notebook owner if a scheduled run breaks.

## Limitations

This analysis uses a public dataset from a Portuguese bank, not Navy Federal's own member data, so the absolute rates and dollar figures are illustrative. The profit plan depends entirely on the stated cost and value assumptions, and the label here is a term-deposit subscription, which would need re-derivation (for example, account opened within 30 days of contact) on credit-union tables. The models capture association, not causation; campaign impact requires the randomized holdout described above.
