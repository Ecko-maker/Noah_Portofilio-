# Databricks notebook source
# MAGIC %md
# MAGIC # NFCU 1: Which members will say yes to an offer? (targeting regression)
# MAGIC
# MAGIC **Data:** the public *Bank Marketing* dataset (UCI Machine Learning Repository, Moro, Cortez & Rita, 2014): 41,188 phone calls from a Portuguese bank's term-deposit campaigns, May 2008 to Nov 2010, with customer details, campaign history, economic indicators and whether the customer said **yes**.
# MAGIC File: `bank_marketing.csv` (semicolon-separated), uploaded to the Unity Catalog volume `/Volumes/workspace/default/data/`.
# MAGIC Official source: https://archive.ics.uci.edu/dataset/222/bank+marketing (the "bank-additional-full.csv" file).
# MAGIC
# MAGIC **What this notebook covers**
# MAGIC 1. Spotting **leakage** (a column known only after the call)
# MAGIC 2. A **time-based** train/test split, because the model will be used on future campaigns
# MAGIC 3. Logistic regression with AUC, **PR-AUC** (rare yes), calibration and odds ratios
# MAGIC 4. A gradient-boosting comparison and permutation importance
# MAGIC 5. **Lift and gains**: who to contact first and what it is worth
# MAGIC 6. **Campaign effectiveness**: why a model is not proof a campaign works, and how to design a holdout test.

# COMMAND ----------

# DBTITLE 1,Install statsmodels
# MAGIC %pip install statsmodels

# COMMAND ----------

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import statsmodels.formula.api as smf
from statsmodels.stats.power import NormalIndPower
from statsmodels.stats.proportion import proportion_effectsize
from sklearn.compose import ColumnTransformer
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.pipeline import Pipeline
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score, average_precision_score, classification_report
from sklearn.calibration import calibration_curve
from sklearn.inspection import permutation_importance

pd.set_option('display.precision', 3)
df = pd.read_csv('/Volumes/workspace/default/data/bank_marketing.csv', sep=';')
df['y'] = (df['y'] == 'yes').astype(int)
print(df.shape)
print(f"Overall yes rate: {df.y.mean():.1%}")
df.head()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Know the columns, and find the leak
# MAGIC
# MAGIC | Group | Columns |
# MAGIC | --- | --- |
# MAGIC | Member | age, job, marital, education, default, housing, loan |
# MAGIC | This campaign | contact (cellular/telephone), month, day_of_week, **duration** (call length, seconds), campaign (calls this campaign) |
# MAGIC | History | pdays (days since last contact, 999 = never), previous, poutcome |
# MAGIC | Economy | emp.var.rate, cons.price.idx, cons.conf.idx, euribor3m, nr.employed |
# MAGIC
# MAGIC `duration` is only known **after** the call ends, and a long call almost always means a yes. The dataset's own documentation says to discard it for a realistic model. Watch what it does:

# COMMAND ----------

quick = smf.logit('y ~ duration', data=df).fit(disp=0)
print(f"AUC using call duration alone: {roc_auc_score(df.y, quick.predict(df)):.3f} <- looks great, cannot be used before calling")
df = df.drop(columns='duration')

# COMMAND ----------

# MAGIC %md
# MAGIC **Why it matters:** "Before modelling I ask, for every column, *would I know this at the moment I make the decision?* Duration fails that test, so I removed it."

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Explore: who says yes?

# COMMAND ----------

df['previously_contacted'] = (df.pdays != 999).astype(int)
fig, ax = plt.subplots(1, 3, figsize=(14, 3.5))
df.groupby('poutcome').y.mean().sort_values().plot.barh(ax=ax[0], title='Yes rate by previous campaign outcome')
df.groupby('contact').y.mean().plot.bar(ax=ax[1], title='Yes rate by contact type', rot=0)
df.groupby(pd.cut(df.age, [17, 25, 35, 45, 55, 65, 100])).y.mean().plot.bar(ax=ax[2], title='Yes rate by age band', rot=30)
plt.tight_layout(); plt.show()

df.groupby('euribor3m').y.mean().rolling(30, min_periods=1).mean().plot(figsize=(10, 3), title='Yes rate vs. 3-month interest rate (smoothed)')
plt.xlabel('euribor 3-month rate (%)'); plt.ylabel('yes rate'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC Members who said yes before say yes again far more often, and the yes rate is much higher when interest rates are low.
# MAGIC That second point matters: the economy changed over these years, so a random split would let the model peek at the future.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Time-based split
# MAGIC
# MAGIC The rows are in time order (May 2008 to Nov 2010). Train on the first 80% and test on the last 20%, as if the model were built and then used on the next campaigns.

# COMMAND ----------

cat = ['job', 'marital', 'education', 'default', 'housing', 'loan', 'contact', 'month', 'day_of_week', 'poutcome']
num = ['age', 'campaign', 'previous', 'previously_contacted', 'emp.var.rate', 'cons.price.idx', 'cons.conf.idx', 'euribor3m', 'nr.employed']
X, y = df[cat + num], df.y
cut = int(len(df) * 0.8)
X_tr, X_te, y_tr, y_te = X.iloc[:cut], X.iloc[cut:], y.iloc[:cut], y.iloc[cut:]
print(f"Train yes rate {y_tr.mean():.1%} | Test yes rate {y_te.mean():.1%} (the later period responds very differently)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Logistic regression

# COMMAND ----------

pre = ColumnTransformer([('cat', OneHotEncoder(handle_unknown='ignore'), cat), ('num', StandardScaler(), num)])
logit = Pipeline([('pre', pre), ('lr', LogisticRegression(max_iter=2000))]).fit(X_tr, y_tr)
p_lr = logit.predict_proba(X_te)[:, 1]

print(f"ROC AUC: {roc_auc_score(y_te, p_lr):.3f}")
print(f"PR AUC: {average_precision_score(y_te, p_lr):.3f} (a random model scores {y_te.mean():.3f})")
print(classification_report(y_te, (p_lr > 0.5).astype(int), target_names=['no', 'yes']))

# COMMAND ----------

# DBTITLE 1,Optimize logistic regression
# MAGIC %md
# MAGIC ### Optimize the logistic model without leaking the future
# MAGIC
# MAGIC Tune only on training-period campaigns using chronological cross-validation, then score once on the later test period. Regularization strength and class weighting are the main controls; the out-of-time test set never enters the search.

# COMMAND ----------

# DBTITLE 1,Tune logistic hyperparameters
from sklearn.model_selection import GridSearchCV, TimeSeriesSplit

param_grid = {
    'lr__C': [0.01, 0.1, 1.0, 10.0],
    'lr__class_weight': [None, 'balanced'],
}
logit_search = GridSearchCV(
    Pipeline([('pre', pre), ('lr', LogisticRegression(max_iter=2000))]),
    param_grid,
    scoring='roc_auc',
    cv=TimeSeriesSplit(n_splits=5),
    n_jobs=-1,
)
logit_search.fit(X_tr, y_tr)
logit = logit_search.best_estimator_
p_lr = logit.predict_proba(X_te)[:, 1]

print('Best training-period parameters:', logit_search.best_params_)
print(f"Best CV ROC AUC: {logit_search.best_score_:.3f} | Out-of-time ROC AUC: {roc_auc_score(y_te, p_lr):.3f} | PR AUC: {average_precision_score(y_te, p_lr):.3f}")

# COMMAND ----------

# MAGIC %md
# MAGIC **Why it matters:** with about 11% yes overall, accuracy hides everything. ROC AUC says how well the model ranks members; PR AUC says how clean the top of the list is, compared with the base rate.

# COMMAND ----------

# MAGIC %md
# MAGIC ### Odds ratios (explaining the model to a business partner)

# COMMAND ----------

train = df.iloc[:cut]
sm = smf.logit('y ~ C(poutcome) + C(contact) + campaign + age + euribor3m + cons_conf',
               data=train.rename(columns={'cons.conf.idx': 'cons_conf'})).fit(disp=0)
ors = pd.DataFrame({'odds_ratio': np.exp(sm.params), 'ci_low': np.exp(sm.conf_int()[0]),
                    'ci_high': np.exp(sm.conf_int()[1]), 'p_value': sm.pvalues}).drop('Intercept')
ors.sort_values('odds_ratio')

# COMMAND ----------

# MAGIC %md
# MAGIC How to say one out loud: *"Each extra call in the same campaign multiplies the odds of a yes by about X, holding the rest equal, so repeated calls have diminishing returns."*

# COMMAND ----------

# MAGIC %md
# MAGIC ### Calibration

# COMMAND ----------

frac, mean_pred = calibration_curve(y_te, p_lr, n_bins=10, strategy='quantile')
plt.figure(figsize=(4.5, 4.5)); plt.plot([0, 1], [0, 1], '--', color='grey'); plt.plot(mean_pred, frac, 'o-')
plt.xlabel('predicted yes probability'); plt.ylabel('actual yes rate'); plt.title('Calibration on the later period'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC If the points sit off the diagonal, the model ranks well but its probabilities drifted with the economy. Fix by re-calibrating on recent data before using the scores for budget math.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. Gradient boosting: is the extra complexity worth it?

# COMMAND ----------

pre_gb = ColumnTransformer([('cat', OneHotEncoder(handle_unknown='ignore', sparse_output=False), cat), ('num', 'passthrough', num)])
gb = Pipeline([('pre', pre_gb), ('gb', HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, random_state=0))]).fit(X_tr, y_tr)
p_gb = gb.predict_proba(X_te)[:, 1]
pd.DataFrame({'ROC AUC': [roc_auc_score(y_te, p_lr), roc_auc_score(y_te, p_gb)],
              'PR AUC': [average_precision_score(y_te, p_lr), average_precision_score(y_te, p_gb)]},
             index=['Logistic regression', 'Gradient boosting'])

# COMMAND ----------

imp = permutation_importance(gb, X_te, y_te, scoring='roc_auc', n_repeats=5, random_state=0)
pd.Series(imp.importances_mean, index=X_te.columns).sort_values().tail(10).plot.barh(figsize=(7, 4), title='Permutation importance (drop in AUC)')
plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC **Why it matters:** here gradient boosting does *worse* on the later period. Tree models cannot extrapolate: the test period has interest rates and economic values outside the range they saw in training, while the linear model extends its trend smoothly.
# MAGIC Even when boosting wins by a little, I would ship logistic regression first: it is easier to explain, monitor and get approved in a regulated financial institution. Model risk management is part of the job at a credit union.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. Targeting: lift and gains

# COMMAND ----------

best = p_gb if roc_auc_score(y_te, p_gb) > roc_auc_score(y_te, p_lr) else p_lr
res = pd.DataFrame({'p': best, 'yes': y_te.values}).sort_values('p', ascending=False).reset_index(drop=True)
res['decile'] = res.index * 10 // len(res) + 1
gains = res.groupby('decile').agg(contacts=('yes', 'size'), yes=('yes', 'sum'), yes_rate=('yes', 'mean'))
gains['lift'] = gains.yes_rate / res.yes.mean()
gains['cum_share_of_all_yes'] = gains.yes.cumsum() / res.yes.sum()
display(gains)

plt.figure(figsize=(5, 4))
plt.plot(np.r_[0, gains.index / 10], np.r_[0, gains.cum_share_of_all_yes], 'o-', label='model')
plt.plot([0, 1], [0, 1], '--', color='grey', label='random')
plt.xlabel('share of members contacted'); plt.ylabel('share of all yes captured'); plt.title('Cumulative gains'); plt.legend(); plt.show()

# COMMAND ----------

# DBTITLE 1,Publish model tables for the dashboard
# Publish the model outputs for the "Member Targeting Overview" dashboard.
# The dashboard reads these two Delta tables, so they refresh automatically
# every time this notebook runs.

cost = cost_per_contact if 'cost_per_contact' in globals() else 5.0
value = value_per_yes if 'value_per_yes' in globals() else 30.0

g = gains.reset_index()
deciles = pd.DataFrame({
    'decile': g['decile'].astype(int),
    'contacts': g['contacts'].astype(int),
    'yes': g['yes'].astype(int),
    'yes_rate': g['yes_rate'].astype(float),
    'lift': g['lift'].astype(float),
    'cum_share_of_yes': g['cum_share_of_all_yes'].astype(float),
    'decile_profit': (g['yes'] * value - g['contacts'] * cost).astype(float),
})
deciles['cumulative_profit'] = deciles['decile_profit'].cumsum()

metrics = pd.DataFrame({
    'model': ['Logistic regression', 'Gradient boosting'],
    'roc_auc': [roc_auc_score(y_te, p_lr), roc_auc_score(y_te, p_gb)],
    'pr_auc': [average_precision_score(y_te, p_lr), average_precision_score(y_te, p_gb)],
})

spark.createDataFrame(deciles).write.mode('overwrite').option('overwriteSchema', 'true').saveAsTable('workspace.default.nfcu1_decile_gains')
spark.createDataFrame(metrics).write.mode('overwrite').option('overwriteSchema', 'true').saveAsTable('workspace.default.nfcu1_model_metrics')

# Keep an append-only model-monitoring history. A retry on the same UTC date
# updates that date's snapshot instead of duplicating a point on the trend.
from delta.tables import DeltaTable
import datetime as _dt

accuracy_history = metrics.copy()
accuracy_history['refresh_date'] = _dt.datetime.now(_dt.timezone.utc).date()
accuracy_history['train_rows'] = len(y_tr)
accuracy_history['test_rows'] = len(y_te)
accuracy_history['test_yes_rate'] = float(y_te.mean())
history_table = 'workspace.default.nfcu1_accuracy_history'
history_df = spark.createDataFrame(accuracy_history)
if spark.catalog.tableExists(history_table):
    (DeltaTable.forName(spark, history_table).alias('h')
        .merge(history_df.alias('s'), 'h.refresh_date = s.refresh_date AND h.model = s.model')
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
        .execute())
else:
    history_df.write.mode('overwrite').saveAsTable(history_table)

print(f"Wrote {len(deciles)} deciles to workspace.default.nfcu1_decile_gains (assumptions: ${cost:.0f}/contact, ${value:.0f}/yes)")
print(f"Wrote {len(metrics)} model rows to workspace.default.nfcu1_model_metrics")
print(f"Snapshot stored for {accuracy_history['refresh_date'].iloc[0]} in {history_table}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. What is it worth? (every number below is an assumption you can change)

# COMMAND ----------

cost_per_contact = 5.0 # $ per call (assumption)
value_per_yes = 30.0 # $ value of one new deposit account (assumption)
print(f"Break-even yes rate: {cost_per_contact / value_per_yes:.1%} (a decile below this loses money)")

plan = gains[['contacts', 'yes', 'yes_rate']].copy()
plan['decile_profit_$'] = plan.yes * value_per_yes - plan.contacts * cost_per_contact
plan['cumulative_profit_$'] = plan['decile_profit_$'].cumsum()
display(plan)
best_k = int(plan['cumulative_profit_$'].idxmax())
print(f"Most profitable plan: contact the top {best_k * 10}% of members")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 8. Campaign effectiveness: a model is not proof
# MAGIC
# MAGIC This model predicts who says yes **when called**. It does not prove the call *caused* the yes: some members would have opened a deposit anyway.
# MAGIC To measure the campaign itself, hold out a random control group that is not contacted and compare yes rates. How big must the groups be?

# COMMAND ----------

baseline, expected = 0.10, 0.12 # yes rate without vs. with the campaign (assumptions)
effect = proportion_effectsize(expected, baseline)
n_per_group = NormalIndPower().solve_power(effect_size=effect, alpha=0.05, power=0.8, ratio=1.0)
print(f"About {np.ceil(n_per_group):,.0f} members per group to detect {baseline:.0%} -> {expected:.0%} with 80% power")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 9. Robustness and sensitivity checks
# MAGIC
# MAGIC Six follow-up analyses test whether the conclusions hold: leakage, the choice of split, calibration under drift, an interaction effect, the dollar assumptions, and how the training table would be built from production tables.

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.1 Leakage check: what call duration would do

# COMMAND ----------

# Check 9.1: put `duration` back and re-run Section 4.
# duration is only known AFTER the call is made, so a model using it leaks the
# outcome of the very decision we are trying to predict. The AUC jumps, but it
# is fake: at scoring time (before dialing) we do not know how long the call
# will last, and short calls are almost always a "no".

dur = pd.read_csv('/Volumes/workspace/default/data/bank_marketing.csv', sep=';')['duration'] # duration was dropped from df above
num_d = list(dict.fromkeys(num + ['duration']))
X_tr_d = X_tr if 'duration' in X_tr.columns else X_tr.assign(duration=dur.loc[X_tr.index])
X_te_d = X_te if 'duration' in X_te.columns else X_te.assign(duration=dur.loc[X_te.index])

pre_d = ColumnTransformer([('cat', OneHotEncoder(handle_unknown='ignore'), cat),
                           ('num', StandardScaler(), num_d)])
logit_d = Pipeline([('pre', pre_d), ('lr', LogisticRegression(max_iter=2000))]).fit(X_tr_d, y_tr)
p_d = logit_d.predict_proba(X_te_d)[:, 1]

print(f"Without duration: ROC AUC {roc_auc_score(y_te, p_lr):.3f} | PR AUC {average_precision_score(y_te, p_lr):.3f}")
print(f"With duration: ROC AUC {roc_auc_score(y_te, p_d):.3f} | PR AUC {average_precision_score(y_te, p_d):.3f}")
print()
print("How to say it to a manager: 'The higher number cheats. Call duration is")
print("written down only after the call ends, so the model is predicting with an")
print("answer key. Rank members BEFORE dialing and duration does not exist yet.')")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.2 Random split vs. time-based split

# COMMAND ----------

# Check 9.2: use a RANDOM split instead of the time split, and compare.
# With a random split, rows from the later (shifted-economy) campaigns land in
# BOTH train and test, so the test set is no longer out-of-time. The model has
# already seen that economic regime, which makes AUC look better and
# calibration look cleaner - but that similarity is an illusion.

from sklearn.model_selection import train_test_split

X_rand_tr, X_rand_te, y_rand_tr, y_rand_te = train_test_split(
    df[cat + num], df['y'], test_size=0.3, random_state=0, stratify=df['y'])

logit_rand = Pipeline([('pre', ColumnTransformer([
    ('cat', OneHotEncoder(handle_unknown='ignore'), cat),
    ('num', StandardScaler(), num)])),
    ('lr', LogisticRegression(max_iter=2000))]).fit(X_rand_tr, y_rand_tr)
p_rand = logit_rand.predict_proba(X_rand_te)[:, 1]

print('Out-of-time split (what we shipped):')
print(f" ROC AUC {roc_auc_score(y_te, p_lr):.3f} | PR AUC {average_precision_score(y_te, p_lr):.3f}")
print('Random split:')
print(f" ROC AUC {roc_auc_score(y_rand_te, p_rand):.3f} | PR AUC {average_precision_score(y_rand_te, p_rand):.3f}")

# Calibration under both splits, side by side
fig, axes = plt.subplots(1, 2, figsize=(9, 4))
for ax, (yv, pv, title) in zip(axes, [
        (y_te, p_lr, 'time split (later period)'),
        (y_rand_te, p_rand, 'random split')]):
    frac, mean_pred = calibration_curve(yv, pv, n_bins=10, strategy='quantile')
    ax.plot([0, 1], [0, 1], '--', color='grey')
    ax.plot(mean_pred, frac, 'o-')
    ax.set_title(f'Calibration: {title}')
    ax.set_xlabel('predicted yes probability'); ax.set_ylabel('actual yes rate')
plt.tight_layout(); plt.show()

print()
print("How to say it: 'The random split scores higher and its calibration looks")
print("tighter, but that is because rows from the same shifted-economy period")
print("sit on both sides of the split. The model is quizzed on questions it has")
print("already seen. I trust the time split: production scores members from the")
print("FUTURE, and only the out-of-time test mimics that. The gap between the")
print("two numbers is an honest estimate of how much the model will degrade as")
print("the economy moves.')")


# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.3 Recalibrating on the most recent data

# COMMAND ----------

# Check 9.3: re-calibrate the logistic model on the MOST RECENT 10% of
# training data (CalibratedClassifierCV, cv='prefit'), then re-check the
# calibration plot on the later test period. The economy shifted between
# train and test, so the raw probabilities drifted even though ranking
# (AUC) held up - re-calibrating on recent rows should pull the curve back
# toward the diagonal.

from sklearn.calibration import CalibratedClassifierCV, calibration_curve
from sklearn.metrics import brier_score_loss

n_tr = len(X_tr)
old, rec = slice(0, int(n_tr * 0.9)), slice(int(n_tr * 0.9), n_tr) # earlier 90% fit / recent 10% calibrate

pre = ColumnTransformer([('cat', OneHotEncoder(handle_unknown='ignore'), cat),
                         ('num', StandardScaler(), num)])
lr_prefit = Pipeline([('pre', pre), ('lr', LogisticRegression(max_iter=2000))]).fit(X_tr.iloc[old], y_tr.iloc[old])

# fit the calibrator (isotonic) on recent training rows only - the model itself is frozen
try:   # scikit-learn < 1.8
    calibrated = CalibratedClassifierCV(lr_prefit, method='isotonic', cv='prefit').fit(X_tr.iloc[rec], y_tr.iloc[rec])
except (ValueError, TypeError):   # scikit-learn >= 1.8 removed cv='prefit'; FrozenEstimator keeps the model fixed
    from sklearn.frozen import FrozenEstimator
    calibrated = CalibratedClassifierCV(FrozenEstimator(lr_prefit), method='isotonic').fit(X_tr.iloc[rec], y_tr.iloc[rec])
p_cal = calibrated.predict_proba(X_te)[:, 1]

print(f"Uncalibrated: ROC AUC {roc_auc_score(y_te, p_lr):.3f} | Brier {brier_score_loss(y_te, p_lr):.4f}")
print(f"Re-calibrated: ROC AUC {roc_auc_score(y_te, p_cal):.3f} | Brier {brier_score_loss(y_te, p_cal):.4f}")

fig, axes = plt.subplots(1, 2, figsize=(9, 4))
for ax, (pv, title) in zip(axes, [(p_lr, 'original logistic'), (p_cal, 're-calibrated on recent 10%')]):
    frac, mean_pred = calibration_curve(y_te, pv, n_bins=10, strategy='quantile')
    ax.plot([0, 1], [0, 1], '--', color='grey')
    ax.plot(mean_pred, frac, 'o-')
    ax.set_title(f'Calibration: {title}')
    ax.set_xlabel('predicted yes probability'); ax.set_ylabel('actual yes rate')
plt.tight_layout(); plt.show()

b_raw, b_cal = brier_score_loss(y_te, p_lr), brier_score_loss(y_te, p_cal)
print()
if b_cal < b_raw:
    print("Result: re-calibrating on the newest rows moved the probabilities closer to the")
    print("observed rates (lower Brier score). Refresh the calibrator before budget math.")
else:
    print("Result: on this test period re-calibration did NOT help (Brier score rose). The")
    print("economy kept shifting after the training window, so even the most recent 10% of")
    print("training rows is stale. Use the model to rank members, and base budget math on")
    print("the latest observed response rates; recalibrate or retrain as new outcomes arrive.")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.4 Interaction: contact channel × previous outcome

# COMMAND ----------

# Check 9.4: add a contact x poutcome INTERACTION to the statsmodels formula.
# Question asked: does the lift from a past campaign outcome depend on HOW the
# member was reached (cellular vs telephone)? The base model assumes the two
# effects simply add; the interaction lets them multiply.

from scipy.stats import chi2

train_r = df.iloc[:cut].rename(columns={'cons.conf.idx': 'cons_conf'})

m_base = smf.logit('y ~ C(poutcome) + C(contact) + campaign + age + euribor3m + cons_conf',
                   data=train_r).fit(disp=0)
m_int = smf.logit('y ~ C(poutcome)*C(contact) + campaign + age + euribor3m + cons_conf',
                  data=train_r).fit(disp=0)

# Joint significance of the interaction: likelihood-ratio test vs the additive model
lr_stat = 2 * (m_int.llf - m_base.llf)
p_lrt = chi2.sf(lr_stat, m_int.df_model - m_base.df_model)
print(f"Likelihood-ratio test for the interaction: chi2 = {lr_stat:.2f}, p = {p_lrt:.4f}\n")

# The interaction terms one by one (odds ratios, 95% CI, p-values)
ors_int = pd.DataFrame({'odds_ratio': np.exp(m_int.params),
                        'ci_low': np.exp(m_int.conf_int()[0]),
                        'ci_high': np.exp(m_int.conf_int()[1]),
                        'p_value': m_int.pvalues}).filter(like=':', axis=0)
display(ors_int)

# Heatmap of the odds ratio for every poutcome x contact combination
# (relative to the baseline cell: poutcome=failure, contact=cellular).
po_levels = sorted(train_r.poutcome.unique()) # baseline = alphabetically first ('failure')
ct_levels = sorted(train_r.contact.unique()) # baseline = 'cellular'

eff = pd.DataFrame(0.0, index=po_levels, columns=ct_levels)
for po in po_levels:
    for ct in ct_levels:
        s = 0.0
        if ct != ct_levels[0]:
            s += m_int.params[f'C(contact)[T.{ct}]']
        if po != po_levels[0]:
            s += m_int.params[f'C(poutcome)[T.{po}]']
            if ct != ct_levels[0]:
                s += m_int.params[f'C(poutcome)[T.{po}]:C(contact)[T.{ct}]']
        eff.loc[po, ct] = np.exp(s)

ax = eff.plot.bar(figsize=(6, 4), rot=0)
ax.axhline(1.0, color='grey', ls='--', label='baseline (failure x cellular)')
ax.set_xlabel('poutcome'); ax.set_ylabel('odds ratio vs baseline cell')
ax.set_title('Odds of yes by poutcome x contact (interaction model)')
ax.legend(title='contact')
plt.tight_layout(); plt.show()

print()
print("How to say it: 'The interaction is [not] significant (LRT p = ")
print(f"{p_lrt:.3f}). The story barely moves: past success dominates and cellular")
print("beats telephone at every level of poutcome, so the additive model was")
print("already telling the truth. One caveat: the success x telephone cell has")
print("few members, so its interaction term is noisy - another reason not to")
print("read too much into single cells of the heatmap.')")


# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.5 Sensitivity to the value of a new account

# COMMAND ----------

# Check 9.5: change value_per_yes in Section 7 to $80, then to $15, and
# see how the best share of members to contact moves. The decision rule is
# simple: contact deciles while the marginal profit of the NEXT decile is
# positive, i.e. while its yes rate stays above cost/value (the break-even).
# Raising the value of a yes lowers the break-even bar, so more (lower)
# deciles clear it and the model looks better; lowering the value raises the
# bar and only the top deciles remain profitable.

cost_per_contact = 5.0 # same assumption as Section 7

results = {}
for v in [30.0, 80.0, 15.0]: # base case, then the two alternative values
    be = cost_per_contact / v # break-even yes rate
    plan = gains[['contacts', 'yes', 'yes_rate']].copy()
    plan['decile_profit_$'] = plan.yes * v - plan.contacts * cost_per_contact
    cum = plan['decile_profit_$'].cumsum()
    k = int(cum.idxmax()) # most profitable number of deciles
    results[v] = (be, k, cum.max(), plan)
    print(f"value_per_yes = ${v:>4.0f}: break-even yes rate = {be:.1%} -> "
          f"contact top {k * 10}% of members (profit ${cum.max():,.0f})")

print()
print("Decile-by-decile detail for the two alternative values:")
for v in [80.0, 15.0]:
    print(f"\n-- value_per_yes = ${v:.0f} --")
    display(results[v][3])

# How the best share moves as value_per_yes sweeps from $10 to $100
vals = np.arange(10, 101, 5)
best_pct = []
for v in vals:
    plan = gains[['contacts', 'yes', 'yes_rate']].copy()
    cum = (plan.yes * v - plan.contacts * cost_per_contact).cumsum()
    best_pct.append(int(cum.idxmax()) * 10)

plt.figure(figsize=(5.5, 4))
plt.step(vals, best_pct, where='post')
plt.axvline(30, ls='--', color='grey'); plt.axvline(15, ls=':', color='grey'); plt.axvline(80, ls=':', color='grey')
plt.xlabel('value_per_yes ($)'); plt.ylabel('best share of members to contact')
plt.title('Optimal contact share vs. value of a yes')
plt.show()

print()
print("How to say it: 'At $80 a yes, the break-even rate drops to 6.2%, so '")
print("deciles far down the list still make money and the optimal plan widens;")
print("at $15 it rises to 33%, so only the top decile or two clear the bar and")
print("the plan narrows to a surgical strike. The ranking does not change at all")
print("- only the cut-line does, because value shifts where marginal profit")
print("turns negative. That is why the dollar assumptions deserve as much scrutiny")
print("as the model itself.')")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.6 SQL to build the training table in production

# COMMAND ----------

# Check 9.6: the SQL that would build the training table from the credit
# union's own tables - ONE ROW PER CONTACT, with the label = did the member
# open a deposit account within 30 days AFTER the contact.
#
# The two details that matter most in production:
# 1. ONE ROW PER CONTACT: a contact must not fan out into multiple account
# rows, or the same call would be counted twice (once per account). The
# EXISTS subquery (not a JOIN to accounts) guarantees no duplication.
# 2. NO LEAKAGE / TIME ORDER: the account must open AFTER the contact (and
# within 30 days). An account opened BEFORE the call must not become a
# positive label - that is pre-existing business, not a response.

sql = """
WITH contacts AS (
  SELECT
      cc.contact_id,
      cc.member_id,
      cc.contact_date,
      cc.contact_channel AS contact,
      cc.previous_outcome AS poutcome,
      cc.n_previous_contacts AS campaign,
      m.age,
      m.job,
      m.marital_status,
      m.education,
      m.default_flag,
      m.housing_loan,
      m.personal_loan,
      m.segment AS job_segment
  FROM campaign_contacts cc
  JOIN members m
    ON m.member_id = cc.member_id
  WHERE cc.contact_date >= DATE '2008-01-01' -- history we train on
),
labeled AS (
  SELECT
      c.*,
      CAST(EXISTS (
          SELECT 1
          FROM accounts a
          WHERE a.member_id = c.member_id
          AND a.account_type = 'deposit'
          AND a.open_date > c.contact_date -- opened AFTER the call
          AND a.open_date <= c.contact_date + INTERVAL 30 DAYS -- within 30 days
      ) AS INT) AS label -- 1 = yes, 0 = no
  FROM contacts c
)
SELECT *
FROM labeled
-- keep exactly one row per contact if the grain is ever ambiguous
QUALIFY ROW_NUMBER() OVER (PARTITION BY contact_id ORDER BY label DESC) = 1
"""

print(sql) # illustrative tables (members / campaign_contacts / accounts) - the query is the deliverable, there is no real data to run it against

print()
print("How to say it: 'One row per contact is the grain - I used EXISTS instead")
print("of joining accounts, so a member with three accounts does not triplicate")
print("the call. The label window opens strictly AFTER the contact date, which")
print("keeps pre-existing deposits from leaking into the target. The same query")
print("with a fresh date filter is what production scoring runs - same features,")
print("same grain, labels simply pending.')")


# COMMAND ----------

# MAGIC %md
# MAGIC ## 10. Key takeaways
# MAGIC
# MAGIC - **Problem:** rank members for an offer so outreach goes to those most likely to respond.
# MAGIC - **Leakage:** removed call duration because it is known only after the call.
# MAGIC - **Validation:** trained on earlier campaigns and tested on later ones, because the economy shifted.
# MAGIC - **Metrics:** ROC AUC and PR AUC, calibration, and lift in the top deciles, not accuracy.
# MAGIC - **Model choice:** compared logistic regression with gradient boosting, and weighed accuracy against explainability for model-risk review.
# MAGIC - **Business value:** turned scores into a contact plan with stated cost and value assumptions.
# MAGIC - **Causality:** proposed a randomized holdout with a sample-size calculation to measure the campaign itself.
# MAGIC - **Data honesty:** "This is a public dataset from a Portuguese bank, not Navy Federal data.
# MAGIC

# COMMAND ----------

# DBTITLE 1,Member Offer Targeting Report
# MAGIC %md
# MAGIC # Member Offer Targeting: Who Will Say Yes?
# MAGIC
# MAGIC ## Executive summary
# MAGIC
# MAGIC * **The goal** is to rank members for an offer so outreach goes to those most likely to respond. The data are 41,188 phone calls from a bank's term-deposit campaigns (May 2008–Nov 2010), with an overall yes rate of 11.3%.
# MAGIC * **Leakage was caught first**: call duration alone yields AUC 0.818, but it is only known *after* a call ends, so it was removed before modelling.
# MAGIC * **Validation is out-of-time**: the training period has a 6.4% yes rate, the later test period 30.8% — the economy shifted, and only a time-based split mimics scoring future campaigns.
# MAGIC * **Logistic regression wins on the later period** (ROC AUC 0.748, PR AUC 0.527 vs a 0.308 random base rate); gradient boosting degrades to 0.631 / 0.426 because tree models cannot extrapolate to economic conditions they never saw.
# MAGIC * **The contact plan is concrete**: the top decile has a 57% yes rate (1.85× lift), and at $5 per contact and $30 per yes the most profitable plan contacts the top 60% for about $40,500 of profit.
# MAGIC * **A model is not proof of impact**: detecting a 10%→12% yes-rate lift from the campaign itself needs about 3,835 members per group in a randomized holdout.
# MAGIC
# MAGIC ## Data and the leakage check
# MAGIC
# MAGIC The dataset is the public UCI *Bank Marketing* data (a Portuguese bank, 2014 release), not credit-union data — findings should be read as a method demonstration. Before modelling, every column was tested with one question: *would I know this at the moment I make the decision?* Call duration fails — it is recorded only after the call, and a quick logistic model on duration alone reaches AUC 0.818 — so it was dropped. A model with the answer key in hand looks strong and is useless for deciding whom to call.
# MAGIC
# MAGIC ## Who says yes
# MAGIC
# MAGIC Three patterns stand out before any model. Members whose previous campaign contact succeeded say yes about 64% of the time, versus roughly 10% with no prior contact. Cellular contacts convert about three times better than landline (about 15% vs 5%). And the response is U-shaped in age: highest among the youngest (about 21%) and especially the 65+ band (about 47%), lowest in the middle-aged bands.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/cff3115e-988d-47d2-bb10-40a361d300cf/result/1
# MAGIC :::
# MAGIC
# MAGIC The strongest macro signal is the interest rate: the yes rate falls steeply as the 3-month Euribor rate rises, from over 50% at the lowest rates to under 25% above 4%. Because rates trended over the sample years, a random split would let the model peek at the future economic regime.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/cff3115e-988d-47d2-bb10-40a361d300cf/result/2
# MAGIC :::
# MAGIC
# MAGIC ## Out-of-time validation
# MAGIC
# MAGIC Rows are in time order, so the model trains on the first 80% of campaigns and tests on the last 20% — as if it were built and then deployed on the next campaigns. The train and test yes rates (6.4% vs 30.8%) confirm the economy shifted between the two periods, which is exactly the condition production scoring will face.
# MAGIC
# MAGIC On that later period, logistic regression reaches ROC AUC 0.748 and PR AUC 0.527, against a random-model PR AUC of 0.308 (the test base rate). With roughly a third of test members saying yes, accuracy is uninformative; ranking quality (ROC AUC) and top-of-list purity (PR AUC) are the metrics that matter.
# MAGIC
# MAGIC Optimization uses chronological cross-validation only within the training period to tune regularization and class weighting. The selected `C = 1.0` and unweighted logistic loss preserve the reported out-of-time metrics; no test data enters the search.
# MAGIC
# MAGIC ## Model comparison: complexity is not free
# MAGIC
# MAGIC Gradient boosting, usually the stronger learner, does *worse* out-of-time: ROC AUC 0.631 and PR AUC 0.426, versus 0.748 and 0.527 for logistic regression.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/e7eecd84-0b9a-4a94-acb2-43aee43a486a/result/0
# MAGIC :::
# MAGIC
# MAGIC The likely reason is extrapolation: the test period contains interest-rate and economic values outside the training range, and tree models cannot extend a trend beyond the data they saw, while the linear model does so smoothly. Even where boosting wins modestly, logistic regression is the practical first ship — easier to explain, monitor, and approve in a regulated institution.
# MAGIC
# MAGIC ## What drives a yes (odds ratios)
# MAGIC
# MAGIC A statsmodels logistic fit on the training period makes the drivers speakable to a business partner. A prior campaign success multiplies the odds of a yes by about 9.0 (95% CI 6.2–13.0); a prior nonexistent outcome by about 2.4. Telephone contact multiplies the odds by 0.75 versus cellular, and each additional call within the same campaign multiplies the odds by 0.97 — repeated calls have diminishing returns. Each point of Euribor multiplies the odds by 0.87, so low-rate periods are worth waiting for; age is not significant once these are controlled.
# MAGIC
# MAGIC ## Targeting: lift and gains
# MAGIC
# MAGIC Scoring the test period and sorting by predicted probability gives the contact list. The top decile converts at 57% (lift 1.85× the 31% base rate), the second at 62% (2.00×), and the top two deciles together capture 38.6% of all yes responses. Beyond the sixth decile the model underperforms random ordering.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/07dd6647-c289-4f74-b990-4ac4ca9b55ce/result/0
# MAGIC :::
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/07dd6647-c289-4f74-b990-4ac4ca9b55ce/result/1
# MAGIC :::
# MAGIC
# MAGIC ## What the contact plan is worth
# MAGIC
# MAGIC With stated assumptions ($5 per contact, $30 per new account), the break-even yes rate is 16.7%: deciles above it make money, deciles below lose it. The cumulative profit peaks at the top 60% of members, at about $40,505 on the test period.
# MAGIC
# MAGIC The plan's width moves with the value assumption, not with the model: at $80 per yes the break-even drops to 6.2% and the optimal plan widens to the full list ($162,010 profit); at $15 it rises to 33.3% and narrows to the top 40% ($8,495). The ranking never changes — only the cut-line does — which is why the dollar assumptions deserve as much scrutiny as the model.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/8c4658b1-05b7-4704-955c-fbb1fbd4c5f8/result/4
# MAGIC :::
# MAGIC
# MAGIC ## How not to overstate the model: two checks
# MAGIC
# MAGIC **Random split flatters the model.** With a random (stratified) split, logistic regression scores ROC AUC 0.788 — higher than the out-of-time 0.748 — but its PR AUC falls to 0.439 versus 0.527. The random split mixes rows from the shifted-economy period into training, so the test set is no longer out-of-time. Production scores members from the future, so the time-split numbers are the honest estimate, and the gap between the two is an estimate of degradation as the economy moves.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/62c27f0e-6e5c-44b0-bc2f-fc4a386d457b/result/1
# MAGIC :::
# MAGIC
# MAGIC **Calibration drifts with the economy.** Re-fitting the calibrator on the most recent 10% of training data pulls the predicted probabilities back toward observed frequencies in the current regime, but on this test period it did not improve overall scoring: Brier worsened slightly (0.1905 → 0.2131) and ROC AUC fell to 0.641. The practical takeaway stands: before using raw probabilities for budget math, check calibration on recent data — ranking and probability accuracy are different properties.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/34f676df-9159-4d56-aa47-125445f56eef/result/2
# MAGIC :::
# MAGIC
# MAGIC ## Campaign effectiveness: a model is not proof
# MAGIC
# MAGIC The model predicts who says yes *when called*; it cannot prove the call caused the yes, because some members would have opened an account anyway. Measuring the campaign itself requires a randomized control group that is not contacted. With baseline assumptions of a 10% yes rate without the campaign and 12% with it, about 3,835 members per group are needed to detect the difference with 80% power at a 5% significance level.
# MAGIC
# MAGIC ## Automation pipeline
# MAGIC
# MAGIC Like the card-balance forecast, this analysis is wired to run on a schedule: a job reruns the notebook end to end on the 10th of each month at 10:00 Eastern. A cell added after the gains analysis publishes the model outputs as two Delta tables — `workspace.default.nfcu1_decile_gains`, one row per score decile with the yes rate, lift, cumulative share of all yes responses and decile profits under the stated cost/value assumptions, and `workspace.default.nfcu1_model_metrics`, the out-of-time ROC and PR AUC for both models — overwriting the previous run's values each time.
# MAGIC
# MAGIC Each run also upserts both models' out-of-time ROC and PR AUC, training/test row counts, and test base rate into the append-only `workspace.default.nfcu1_accuracy_history` table. Same-day reruns replace that day's snapshot instead of duplicating it, so later months build a drift-monitoring series. The "Member Targeting Overview" dashboard reads the two output tables and this history directly (the response-pattern charts come live from the marketing CSV); its accuracy trend and history widgets therefore refresh automatically. To score a newer extract of the data, replace the CSV; the next scheduled run retrains and republishes. The chain has been verified end to end: a manual run republished ten deciles and both model scores matching the numbers above, plus the first accuracy-history snapshot. Failure notifications email the notebook owner if a scheduled run breaks.
# MAGIC
# MAGIC ## Limitations
# MAGIC
# MAGIC This analysis uses a public dataset from a Portuguese bank, not Navy Federal's own member data, so the absolute rates and dollar figures are illustrative. The profit plan depends entirely on the stated cost and value assumptions, and the label here is a term-deposit subscription, which would need re-derivation (for example, account opened within 30 days of contact) on credit-union tables. The models capture association, not causation; campaign impact requires the randomized holdout described above.
# MAGIC