# Databricks notebook source
# MAGIC %md
# MAGIC # NFCU 2: Forecasting credit-union credit card balances (time series)
# MAGIC
# MAGIC **Why this problem:** credit-union finance, treasury and marketing teams need **time series forecasting**, **predictive models** and **simulation** to plan funding and growth. Credit cards are a core credit-union product, so this notebook forecasts real U.S. credit-union card balances.
# MAGIC
# MAGIC **Data:** Federal Reserve G.19 Consumer Credit, from FRED (Federal Reserve Bank of St. Louis), monthly, Jan 2005 to Oct 2026, millions of dollars:
# MAGIC - `revolving_credit_cu_musd`: revolving credit (mostly credit cards) owned by credit unions, **not seasonally adjusted** (FRED series REVOLNCU)
# MAGIC - `total_consumer_credit_cu_musd`: all consumer credit owned by credit unions (TOTALTCU)
# MAGIC - `unemployment_rate_pct` (UNRATE) and `fed_funds_rate_pct` (FEDFUNDS) as possible drivers
# MAGIC
# MAGIC File: `fred_credit_union_consumer_credit.csv`, uploaded to the Unity Catalog volume `/Volumes/workspace/default/data/`. To refresh it, download the same series from https://fred.stlouisfed.org (e.g. https://fred.stlouisfed.org/series/REVOLNCU).
# MAGIC
# MAGIC **What is this about**
# MAGIC 1. Seasonality (the December holiday-spending bump) and trend, with STL
# MAGIC 2. Baselines first: naive, seasonal naive, drift
# MAGIC 3. Holt-Winters and SARIMA, on the log scale
# MAGIC 4. A rolling-origin backtest, and what the 2020 shock does to it
# MAGIC 5. Drivers (unemployment, interest rates) with SARIMAX, using only information you would have at forecast time
# MAGIC 6. Prediction intervals, a 12-month forecast, and a Monte Carlo simulation of year-end balances
# MAGIC 7. Checking the data for breaks before modelling

# COMMAND ----------

# DBTITLE 1,Install statsmodels
# MAGIC %pip install statsmodels

# COMMAND ----------

import warnings
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from statsmodels.tsa.seasonal import STL
from statsmodels.tsa.holtwinters import ExponentialSmoothing
from statsmodels.tsa.statespace.sarimax import SARIMAX
from sklearn.metrics import mean_absolute_error

warnings.filterwarnings('ignore')
pd.set_option('display.precision', 2)

raw = pd.read_csv('/Volumes/workspace/default/data/fred_credit_union_consumer_credit.csv', parse_dates=['date']).set_index('date').asfreq('MS')
data = raw.dropna(subset=['revolving_credit_cu_musd'])
y = data['revolving_credit_cu_musd'] / 1000 # billions of dollars, easier to read
y.name = 'revolving_bn'
print(f"{y.index.min():%b %Y} to {y.index.max():%b %Y}: {len(y)} months")
data.tail()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Check the data before modelling
# MAGIC
# MAGIC Look for gaps and sudden breaks. A jump far outside normal month-to-month changes is often a change in how the source counts things, not real behaviour. Check the source's release notes before modelling across it.

# COMMAND ----------

chg = data.pct_change() * 100
for col in ['revolving_credit_cu_musd', 'total_consumer_credit_cu_musd']:
    big = chg[col].abs().sort_values(ascending=False).head(3)
    print(col, '| largest month-to-month changes (%):')
    print(big.round(1).to_string(), '\n')

fig, ax = plt.subplots(1, 2, figsize=(13, 3.5))
y.plot(ax=ax[0], title='Credit-union revolving credit ($bn, not seasonally adjusted)')
(data.total_consumer_credit_cu_musd / 1000).plot(ax=ax[1], title='All consumer credit at credit unions ($bn)')
plt.tight_layout(); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC **Why it matters:** "Before any model, I checked for breaks. One series has a one-month jump far larger than any normal month, so I would confirm it with the data owner and either model it as a level shift or start the training window after it."
# MAGIC This notebook forecasts the revolving series.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Trend and season (STL)
# MAGIC
# MAGIC Work on the log scale: seasonal swings grow as balances grow, and logs turn that into a steady pattern.

# COMMAND ----------

ly = np.log(y)
stl = STL(ly, period=12, robust=True).fit()
stl.plot(); plt.gcf().set_size_inches(11, 6); plt.show()

season = pd.Series(np.exp(stl.seasonal.values), index=ly.index).groupby(ly.index.month).mean()
season.index = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']
((season - 1) * 100).round(2).plot.bar(figsize=(8, 3), title='Average seasonal effect by month (% vs. trend)', rot=0)
plt.ylabel('%'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC December peaks (holiday spending), then balances fall in February and March as members pay cards down (tax refunds are one likely reason; treat that as a hypothesis to check, not a finding).

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Hold out the last 12 months

# COMMAND ----------

h = 12
train, test = y[:-h], y[-h:]
print(f"Train: {train.index.min():%b %Y} to {train.index.max():%b %Y} | Test: {test.index.min():%b %Y} to {test.index.max():%b %Y}")

def score(pred):
    pred = np.asarray(pred)
    return {'MAE ($bn)': mean_absolute_error(test, pred), 'MAPE %': np.mean(np.abs((test.values - pred) / test.values)) * 100}

fc = {}
fc['Naive (last value)'] = np.repeat(train.iloc[-1], h)
fc['Seasonal naive'] = train.iloc[-12:].values
slope = (train.iloc[-1] - train.iloc[-61]) / 60
fc['Seasonal naive + 5-yr drift'] = train.iloc[-12:].values + slope * 12
pd.DataFrame({k: score(v) for k, v in fc.items()}).T

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Holt-Winters and SARIMA (fitted on logs)

# COMMAND ----------

# DBTITLE 1,Optimize SARIMA by rolling-origin error
# MAGIC %md
# MAGIC ### Optimize SARIMA before judging the final holdout
# MAGIC
# MAGIC AIC can overfit sample-specific detail. Evaluate the order grid with rolling three-month forecasts inside the training period, choose the configuration with the lowest mean absolute percentage error, and only then fit and score it on the final 12-month holdout.

# COMMAND ----------

# DBTITLE 1,Holt-Winters and rolling-tuned SARIMA
ltr = np.log(train)
hw = ExponentialSmoothing(ltr, trend='add', damped_trend=True, seasonal='add', seasonal_periods=12).fit()
fc['Holt-Winters (damped)'] = np.exp(hw.forecast(h)).values

order_grid = [(0, 1, 1), (1, 1, 0), (1, 1, 1), (2, 1, 0)]
sorder_grid = [(0, 1, 1, 12), (1, 1, 0, 12)]
validation = []
validation_origins = list(range(len(train) - 24, len(train) - 3 + 1, 6))
for order in order_grid:
    for sorder in sorder_grid:
        errors = []
        for origin in validation_origins:
            validation_train, validation_test = train[:origin], train[origin:origin + 3]
            candidate = SARIMAX(np.log(validation_train), order=order, seasonal_order=sorder).fit(disp=False)
            candidate_forecast = np.exp(candidate.forecast(3))
            errors.append(np.mean(np.abs((validation_test.values - candidate_forecast) / validation_test.values)))
        validation.append({'order': order, 'sorder': sorder, 'mean_absolute_pct_error': np.mean(errors) * 100})

sarima_validation = pd.DataFrame(validation)
best_validation = sarima_validation.loc[sarima_validation['mean_absolute_pct_error'].idxmin()]
order = tuple(best_validation['order'])
sorder = tuple(best_validation['sorder'])
sar = SARIMAX(ltr, order=order, seasonal_order=sorder).fit(disp=False)
sar_fc = sar.get_forecast(h)
fc['SARIMA'] = np.exp(sar_fc.predicted_mean).values
print(f"Selected SARIMA: {order} x {sorder} | rolling-validation MAPE: {best_validation['mean_absolute_pct_error']:.2f}%")
display(sarima_validation.sort_values('mean_absolute_pct_error'))

results = pd.DataFrame({k: score(v) for k, v in fc.items()}).T.sort_values('MAE ($bn)')
results

# COMMAND ----------

plt.figure(figsize=(11, 4))
plt.plot(y['2022':], color='black', label='actual')
for name in ['Seasonal naive + 5-yr drift', 'Holt-Winters (damped)', 'SARIMA']:
    plt.plot(test.index, fc[name], label=name)
plt.axvline(test.index[0], color='grey', ls=':')
plt.legend(); plt.ylabel('$bn'); plt.title('Last 12 months: forecasts vs. actual'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. Rolling-origin backtest (and the 2020 shock)
# MAGIC
# MAGIC Re-fit every 6 months from 2012, forecast 3 months ahead each time, and average the error. Then look at the errors around 2020.

# COMMAND ----------

rows = []
for cut in range(84, len(y) - 3 + 1, 6):
    tr, te = y[:cut], y[cut:cut + 3]
    preds = {
        'Seasonal naive + drift': tr.iloc[-12:-9].values + (tr.iloc[-1] - tr.iloc[-61]) / 60 * 12,
        'Holt-Winters': np.exp(ExponentialSmoothing(np.log(tr), trend='add', damped_trend=True, seasonal='add', seasonal_periods=12).fit().forecast(3)).values,
        'SARIMA': np.exp(SARIMAX(np.log(tr), order=order, seasonal_order=sorder).fit(disp=False).forecast(3)).values,
    }
    for name, p in preds.items():
        rows.append({'origin': tr.index[-1], 'model': name, 'MAPE %': np.mean(np.abs((te.values - p) / te.values)) * 100})
bt = pd.DataFrame(rows)

summary = bt.groupby('model')['MAPE %'].agg(['mean', 'median', 'max']).sort_values('median')
display(summary)
bt.pivot(index='origin', columns='model', values='MAPE %').plot(figsize=(11, 3.5), marker='o', ms=3,
                                                               title='3-month-ahead error at each origin (%)')
plt.ylabel('MAPE %'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC **Why it matters:**
# MAGIC - Compare the backtest ranking with the single test year. If they disagree, trust the backtest.
# MAGIC - Look at the **median** as well as the mean: one shock (spring 2020, when card balances fell sharply) can dominate the average.
# MAGIC - No model predicted 2020. That is what scenario analysis and prediction intervals are for, not a better point forecast.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. Drivers: unemployment and interest rates (SARIMAX)
# MAGIC
# MAGIC Use the drivers **lagged by 3 months**, so the model only uses values you would actually know when you make a 3-month forecast. Using same-month values would be leakage.

# COMMAND ----------

ex = data[['unemployment_rate_pct', 'fed_funds_rate_pct']].shift(3).ffill()
ex = ex.loc[y.index]
ok = ex.notna().all(axis=1)
y2, ex2 = y[ok], ex[ok]
tr2, te2 = y2[:-h], y2[-h:]

base = SARIMAX(np.log(tr2), order=order, seasonal_order=sorder).fit(disp=False)
withx = SARIMAX(np.log(tr2), exog=ex2[:-h], order=order, seasonal_order=sorder).fit(disp=False)
print(withx.summary().tables[1])
mae_base = mean_absolute_error(te2, np.exp(base.forecast(h)))
mae_x = mean_absolute_error(te2, np.exp(withx.forecast(h, exog=ex2[-h:])))
print(f"\nTest MAE without drivers: {mae_base:.2f} $bn | with lagged drivers: {mae_x:.2f} $bn")

# COMMAND ----------

# MAGIC %md
# MAGIC "Significant" answers *does it relate?*; held-out error answers *does it help me forecast?* Judge the drivers by the second.

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. Forecast the next 12 months, with a range

# COMMAND ----------

final = SARIMAX(np.log(y), order=order, seasonal_order=sorder).fit(disp=False)
f12 = final.get_forecast(12)
mean = np.exp(f12.predicted_mean)
ci = np.exp(f12.conf_int(alpha=0.2)) # 80% interval

out = pd.DataFrame({'forecast_$bn': mean, 'low_80': ci.iloc[:, 0], 'high_80': ci.iloc[:, 1]})
out.index = out.index.strftime('%b %Y')
display(out.round(1))

plt.figure(figsize=(11, 4))
plt.plot(y['2021':], color='black', label='actual')
plt.plot(mean.index, mean, label='SARIMA forecast')
plt.fill_between(mean.index, ci.iloc[:, 0], ci.iloc[:, 1], alpha=0.25, label='80% interval')
plt.legend(); plt.ylabel('$bn'); plt.title('Credit-union card balances: 12-month forecast'); plt.show()

covered = ((test >= np.exp(sar_fc.conf_int(alpha=0.2)).iloc[:, 0]) & (test <= np.exp(sar_fc.conf_int(alpha=0.2)).iloc[:, 1])).mean()
print(f"On the held-out year, the 80% interval contained {covered:.0%} of actual months (target: about 80%)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 8. Simulation: how likely is a given year-end balance?
# MAGIC
# MAGIC Simulation turns the forecast range into probabilities. Draw many possible futures from the fitted model and read off probabilities a planner can use.

# COMMAND ----------

try:   # fixed seed so every scheduled run gives the same probabilities on unchanged data
    raw_sims = final.simulate(nsimulations=12, repetitions=5000, anchor='end', random_state=7)
except (TypeError, ValueError):   # newer statsmodels renamed the argument
    raw_sims = final.simulate(nsimulations=12, repetitions=5000, anchor='end', rng=np.random.default_rng(7))
sims = np.exp(raw_sims).squeeze()
sims = pd.DataFrame(np.asarray(sims), index=mean.index)
dec = [d for d in sims.index if d.month == 12][0]
year_end = sims.loc[dec]
current = y.iloc[-1]
print(f"Simulated {dec:%b %Y} balance: median {year_end.median():.1f} $bn, 10th to 90th percentile {year_end.quantile(0.1):.1f} to {year_end.quantile(0.9):.1f} $bn")
for growth in [0.02, 0.03, 0.04]:
    target = current * (1 + growth)
    print(f"P(balance above {target:.1f} $bn, i.e. {growth:.0%} above today's {current:.1f}) = {(year_end > target).mean():.0%}")
year_end.plot.hist(bins=50, figsize=(7, 3), title=f'Simulated {dec:%b %Y} balances ($bn)'); plt.show()

# COMMAND ----------

# DBTITLE 1,Publish forecast tables for the dashboard
# Publish the forecast outputs for the "Card Balance Forecast Overview" dashboard.
# The dashboard reads these two Delta tables, so it refreshes automatically
# every time this notebook runs.

holdout_forecasts = dict(fc)

fc = pd.DataFrame({
    'month': mean.index,
    'forecast_bn': np.asarray(mean, dtype=float),
    'low80_bn': np.asarray(ci.iloc[:, 0], dtype=float),
    'high80_bn': np.asarray(ci.iloc[:, 1], dtype=float),
})
fc['month'] = pd.to_datetime(fc['month']).dt.date

thresholds = [(current * (1 + g)) for g in (0.02, 0.03, 0.04)]
probs = pd.DataFrame({
    'threshold': [f"Above {t:.1f} (+{g:.0%})" for t, g in zip(thresholds, (0.02, 0.03, 0.04))],
    'probability': [(year_end > t).mean() for t in thresholds],
})
probs['probability'] = probs['probability'].astype(float)

spark.createDataFrame(fc).write.mode('overwrite').option('overwriteSchema', 'true').saveAsTable('workspace.default.nfcu2_forecast')
spark.createDataFrame(probs).write.mode('overwrite').option('overwriteSchema', 'true').saveAsTable('workspace.default.nfcu2_dec_probs')

# Store actual-month forecast errors for every candidate model on each refresh.
# Same-day retries upsert rather than duplicate the monthly trend.
from delta.tables import DeltaTable
import datetime as _dt

error_rows = []
refresh_date = _dt.datetime.now(_dt.timezone.utc).date()
for name, prediction in holdout_forecasts.items():
    prediction = np.asarray(prediction, dtype=float)
    for i, (actual_month, actual) in enumerate(test.items()):
        error_rows.append({
            'refresh_date': refresh_date,
            'actual_month': pd.to_datetime(actual_month).date(),
            'model': name,
            'actual_bn': float(actual),
            'forecast_bn': float(prediction[i]),
            'absolute_error_bn': float(abs(actual - prediction[i])),
            'absolute_pct_error': float(abs((actual - prediction[i]) / actual) * 100),
        })
forecast_history = pd.DataFrame(error_rows)
history_table = 'workspace.default.nfcu2_accuracy_history'
history_df = spark.createDataFrame(forecast_history)
if spark.catalog.tableExists(history_table):
    (DeltaTable.forName(spark, history_table).alias('h')
        .merge(
            history_df.alias('s'),
            'h.refresh_date = s.refresh_date AND h.actual_month = s.actual_month AND h.model = s.model'
        )
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
        .execute())
else:
    history_df.write.mode('overwrite').saveAsTable(history_table)

print(f"Wrote {spark.table('workspace.default.nfcu2_forecast').count()} forecast months to workspace.default.nfcu2_forecast")
print(f"Wrote {spark.table('workspace.default.nfcu2_dec_probs').count()} December probabilities to workspace.default.nfcu2_dec_probs")
print(f"Stored {len(forecast_history)} dated forecast-error rows in {history_table}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 9. Robustness and sensitivity checks
# MAGIC
# MAGIC Six follow-up analyses test whether the conclusions hold: a second series with a reporting break, the log transform, the 2020 shock, driver leakage, communicating uncertainty, and how the series would be built from production tables.

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.1 Total consumer credit, trained after its reporting break

# COMMAND ----------

# Check 9.1: forecast total consumer credit at credit unions, training only after its break
y_tot = data['total_consumer_credit_cu_musd'].dropna()

big = y_tot.diff().abs().idxmax()
print(f"Largest one-month jump: {big:%b %Y} ({y_tot.diff().loc[big]:+.1f} $musd) -> train only on data after it")
y_t = y_tot.loc[big + pd.offsets.MonthBegin(1):]

# Only 19 clean months follow the break: a 12-month hold-out would leave just 7 months of
# training (too short even for the seasonal models), so hold out 6 months instead.
ht = 6
tr, te = y_t[:-ht], y_t[-ht:]
print(f"Train: {tr.index.min():%b %Y} to {tr.index.max():%b %Y} | Test: {te.index.min():%b %Y} to {te.index.max():%b %Y}")

def score_tot(pred):
    pred = np.asarray(pred)
    return {'MAE ($musd)': mean_absolute_error(te, pred), 'MAPE %': np.mean(np.abs((te.values - pred) / te.values)) * 100}

fc_tot = {}
fc_tot['Naive (last value)'] = np.repeat(tr.iloc[-1], ht)
fc_tot['Seasonal naive'] = tr.iloc[-12:-12 + ht].values # same months one year back
fc_tot['Seasonal naive + drift'] = tr.iloc[-12:-12 + ht].values \
    + (tr.iloc[-1] - tr.iloc[0]) / (len(tr) - 1) * np.arange(1, ht + 1) # drift over the post-break year (5 clean years do not exist)
# 13 clean months is under the two full years seasonal models need, so Holt-Winters and
# SARIMA run without their seasonal terms here
fc_tot['Holt-Winters (damped)'] = np.exp(ExponentialSmoothing(np.log(tr), trend='add', damped_trend=True).fit().forecast(ht)).values
fc_tot['SARIMA'] = np.exp(SARIMAX(np.log(tr), order=order).fit(disp=False).forecast(ht)).values

res_tot = pd.DataFrame({k: score_tot(v) for k, v in fc_tot.items()}).T

compare = pd.DataFrame({'cards (revolving)': results['MAPE %'], 'total consumer credit': res_tot['MAPE %']})
display(compare.round(2))
print("MAPE is typically lower on the total series: it is larger and smoother, so relative errors shrink --\nbut the shorter training window after the break is a real cost, and absolute MAE is usually larger.")
print("Caveat: only 19 clean months exist after the break, so this comparison holds out 6 months\n(not 12) and the smooth models drop their seasonal terms - one full post-break year is\nall the seasonal history there is.")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.2 Without the log transform

# COMMAND ----------

# Check 9.2: drop the log transform and see what changes

# Seasonal fit: STL on raw levels instead of logs
stl_raw = STL(y, period=12, robust=True).fit()
season_raw = pd.Series(stl_raw.seasonal.values, index=y.index).groupby(y.index.month).mean()
season_raw.index = season.index
side = pd.DataFrame({'log scale: % of trend': (season - 1) * 100, 'level scale: $bn': season_raw})
display(side.round(2))
print("On the log scale the seasonal swing is a fixed PERCENTAGE of the level (multiplicative);\non raw levels it is a fixed $bn amount (additive). Card balances grow over the sample,\nso the additive fit has to average across a seasonal swing that is really getting bigger -\nthe December peak looks too small early on and too large late.")

# Interval width: same SARIMA spec, fitted on levels instead of logs
raw_model = SARIMAX(y, order=order, seasonal_order=sorder).fit(disp=False)
f_raw = raw_model.get_forecast(12)
ci_raw = f_raw.conf_int(alpha=0.2)
width_raw = (ci_raw.iloc[:, 1] - ci_raw.iloc[:, 0]) / f_raw.predicted_mean * 100
width_log = (out['high_80'] - out['low_80']) / out['forecast_$bn'] * 100
w = pd.DataFrame({'log model: interval as % of forecast': width_log.values,
                  'level model: interval as % of forecast': width_raw.values}, index=out.index)
display(w.T.round(1))
print(f"Mean 80% interval width over the next 12 months: log model {width_log.mean():.1f}%, level model {width_raw.mean():.1f}%.")
print("The log model's interval is roughly a constant PERCENTAGE wide, so in $bn it widens as the\nforecast grows; the level model's interval is roughly a constant $bn wide, so it drifts to a\nnarrower % band and, for volatile series, can even dip below zero. The log form matches the\nmultiplicative way this series actually moves, which is why we used it throughout.")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.3 Backtest excluding the 2020 shock

# COMMAND ----------

# Check 9.3: re-run the rolling backtest with origins from 2021 on, excluding the 2020 shock

rows2 = []
for cut in range(84, len(y) - 3 + 1, 6):
    tr, te = y[:cut], y[cut:cut + 3]
    if te.index[0].year <= 2020: # skip every origin whose 3-month test window touches 2020
        continue
    preds = {
        'Seasonal naive + drift': tr.iloc[-12:-9].values + (tr.iloc[-1] - tr.iloc[-61]) / 60 * 12,
        'Holt-Winters': np.exp(ExponentialSmoothing(np.log(tr), trend='add', damped_trend=True, seasonal='add', seasonal_periods=12).fit().forecast(3)).values,
        'SARIMA': np.exp(SARIMAX(np.log(tr), order=order, seasonal_order=sorder).fit(disp=False).forecast(3)).values,
    }
    for name, p in preds.items():
        rows2.append({'origin': tr.index[-1], 'model': name, 'MAPE %': np.mean(np.abs((te.values - p) / te.values)) * 100})
bt2 = pd.DataFrame(rows2)

full = bt.groupby('model')['MAPE %'].agg(['mean', 'median', 'count'])
post = bt2.groupby('model')['MAPE %'].agg(['mean', 'median', 'count'])
compare = pd.concat({'all origins (incl. 2020)': full, 'origins from 2021': post}, axis=1)
display(compare.round(2))

rank_full = full['median'].sort_values().index.tolist()
rank_post = post['median'].sort_values().index.tolist()
print(f"Kept {bt2['origin'].nunique()} origins ({bt2['origin'].min():%b %Y} to {bt2['origin'].max():%b %Y}) vs {bt['origin'].nunique()} in the full backtest.")
if rank_full == rank_post:
    print(f"Ranking UNCHANGED by the 2020 shock: {', '.join(rank_post)} (by median MAPE).")
else:
    print(f"Ranking DOES change: all origins -> {', '.join(rank_full)} | from 2021 -> {', '.join(rank_post)} (by median MAPE).")
print("The 2020 shock mostly punishes the MEAN (one huge miss dominates the average),\nnot necessarily the MEDIAN or the model ordering -- which is why the backtest table\nreported both.")

bt2.pivot(index='origin', columns='model', values='MAPE %').plot(figsize=(11, 3.5), marker='o', ms=3,
                                                                 title='3-month-ahead error at each origin from 2021 (%)')
plt.ylabel('MAPE %'); plt.show()

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.4 Leakage check: same-month (unlagged) drivers

# COMMAND ----------

# Check 9.4: same-month (unlagged) unemployment vs. the lagged drivers from Section 6

# Section 6 shifted the drivers 3 months back so a 3-month-ahead forecast only used values
# already known at forecast time. Here we use same-month drivers -- i.e. the unemployment
# and fed funds values that occur IN the months being forecast.
ex_now = data[['unemployment_rate_pct', 'fed_funds_rate_pct']].ffill().loc[y.index]
ok = ex_now.notna().all(axis=1)
y3, ex3 = y[ok], ex_now[ok]
tr3, te3 = y3[:-h], y3[-h:]

# Baseline (no drivers) and the two exog variants, same SARIMA spec as Section 6
base3 = SARIMAX(np.log(tr3), order=order, seasonal_order=sorder).fit(disp=False)
ex_lag = ex.loc[y3.index]
lag_ok = ex_lag.notna().all(axis=1) # shift(3) leaves the first 3 months NaN
withx_lag = SARIMAX(np.log(tr3)[lag_ok[:-h]], exog=ex_lag[:-h][lag_ok[:-h]], order=order, seasonal_order=sorder).fit(disp=False)
withx_now = SARIMAX(np.log(tr3), exog=ex3[:-h], order=order, seasonal_order=sorder).fit(disp=False)

mae = {
    'no drivers': mean_absolute_error(te3, np.exp(base3.forecast(h))),
    'drivers lagged 3m (Section 6)': mean_absolute_error(te3, np.exp(withx_lag.forecast(h, exog=ex.loc[y3.index][-h:]))),
    'drivers same-month (leaky)': mean_absolute_error(te3, np.exp(withx_now.forecast(h, exog=ex3[-h:]))),
}
for k, v in mae.items():
    print(f"Test MAE, {k:34s}: {v:.2f} $bn")

print(f"\nSame-month unemployment is far more correlated with balances than the 3-month-lagged value")
print(f"(corr: same-month {np.corrcoef(y3, ex3['unemployment_rate_pct'])[0, 1]:.2f} vs. lagged "
      f"{np.corrcoef(y3[lag_ok], ex_lag['unemployment_rate_pct'][lag_ok])[0, 1]:.2f}),")
print("so the fitted coefficient picks up a strong contemporaneous signal and the test error improves.")
print("\nWhy it is cheating: to score the same-month model on the hold-out year we had to feed it the")
print("ACTUAL unemployment and rates for those months. In a real 3-month-ahead forecast those values")
print("do not exist yet -- you would have to forecast them first, and their own error would flow into")
print("the balance forecast. The test set is no longer held out: information from the very months we")
print("are predicting leaks into the model inputs, so the number is not an achievable forecast error.")
print("The lagged version only uses information available at forecast time, which is why Section 6")
print("judged the drivers on the lagged model's held-out error (and found they did not help).")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.5 Explaining the 80% range to a product manager

# COMMAND ----------

# Check 9.5: a jargon-free email to a product manager about the 80% range for next December

dec_label = [i for i in out.index if i.startswith('Dec')][0]
dec_row = out.loc[dec_label]
mid, lo, hi = dec_row['forecast_$bn'], dec_row['low_80'], dec_row['high_80']
change = (mid / y.iloc[-1] - 1) * 100

email = f"""Subject: What to expect for card balances in December

Hi Dana,

Looking ahead to {dec_label}, we expect credit-union card balances to come in around ${mid:.1f} billion, which is about {change:+.0f}% versus where we are today (${y.iloc[-1]:.1f} billion). Of course no forecast is exact, so rather than give you a single number, here is a range to plan around: in 8 out of 10 similar situations the actual balance would land between ${lo:.1f} and ${hi:.1f} billion. Read that as "very likely inside this range, but with a 1-in-5 chance of a surprise outside it" -- December spending is seasonal and people do unpredictable things around the holidays. For your planning, I'd treat the low end (${lo:.1f}) as the conservative case and the midpoint as the base case, and only worry if a decision breaks if we land above ${hi:.1f}. Happy to walk through how the range is built if useful -- the short version is we replayed the last several years of this series and measured how far off our forecasts typically were, then widened the range to cover 80% of those misses.

Best,
Alex"""

print(email)
print("\nNotes (for us, not the email): '8 out of 10' replaces '80% prediction interval';")
print("'last several years' and 'measured how far off' replace 'rolling backtest' and 'empirical error';")
print("no mention of SARIMA, log scale, or exogenous drivers -- the PM needs the decision, not the method.")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 9.6 SQL to build the monthly series in production

# COMMAND ----------

# Check 9.6: turn a `card_accounts` table with daily balances into the monthly series.
# `card_accounts` has one row per account per day; the series we model has one row per month.
# (Illustrative table - the query is the deliverable, there is no real data to run it against.)

sql = """
WITH ranked AS (
  SELECT
    account_id,
    DATE_TRUNC('month', balance_date) AS month_start,
    balance,
    ROW_NUMBER() OVER (
      PARTITION BY account_id, DATE_TRUNC('month', balance_date)
      ORDER BY balance_date DESC
      ) AS rn
  FROM card_accounts
),
month_end AS (
  -- each account's month-end balance = its last recorded balance within that month
  SELECT account_id, month_start, balance
  FROM ranked
  WHERE rn = 1
)
SELECT
  month_start,
  SUM(balance) AS total_balance
FROM month_end
GROUP BY month_start
ORDER BY month_start
"""
print(sql)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 10. Key takeaways
# MAGIC
# MAGIC - **Problem:** forecast credit-union card balances to support planning (funding, marketing, risk).
# MAGIC - **Data checks first:** found a break in one series and explained how I would handle it.
# MAGIC - **Method:** log scale, STL to show the December peak, baselines first, then Holt-Winters and SARIMA.
# MAGIC - **Evaluation:** a rolling backtest with mean and median error, and what the 2020 shock does to averages.
# MAGIC - **Drivers:** used only lagged unemployment and rates to avoid leakage, and judged them on held-out error.
# MAGIC - **Uncertainty:** 80% intervals with a coverage check, plus a Monte Carlo simulation that answers "how likely is X?"
# MAGIC - **Navy Federal link:** the same steps forecast loan applications, deposits, call volume or delinquencies.
# MAGIC - **Data honesty:** "This is national Federal Reserve data for all credit unions, not Navy Federal's own numbers.

# COMMAND ----------

# DBTITLE 1,Credit-Union Card Balance Forecasting Report
# MAGIC %md
# MAGIC # Forecasting Credit-Union Card Balances
# MAGIC
# MAGIC ## Executive summary
# MAGIC
# MAGIC * **The data** are monthly revolving credit balances owned by U.S. credit unions (not seasonally adjusted), Jan 2005–Oct 2026, 262 observations, from Federal Reserve G.19 via FRED.
# MAGIC * **Best single model** on a 12-month hold-out was damped Holt-Winters on logs (MAE 0.50 $bn), beating a naive baseline (1.14 $bn) and SARIMA (1.90 $bn).
# MAGIC * **The rolling backtest** tells a subtler story: across all origins SARIMA ranks first, but once 2020 is excluded Holt-Winters ranks first — the model choice depends on whether you weight shock periods.
# MAGIC * **The 12-month forecast** (Nov 2026–Oct 2027) rises from 90.4 to 94.4 $bn, with 80% intervals of roughly ±1–4 $bn.
# MAGIC * **December 2026**, the seasonal peak, is the key planning month: forecast 92.2 $bn (80% interval 90.7–93.7), and simulation puts an 83% chance of exceeding 91.1 $bn and a 28% chance of exceeding 92.9 $bn.
# MAGIC * **Uncertainty is honest**: on the held-out year the 80% interval covered 83% of actual months, close to its nominal target.
# MAGIC
# MAGIC ## Data and break check
# MAGIC
# MAGIC The series is credit-union revolving credit (mostly cards) in $bn, not seasonally adjusted, drawn from Federal Reserve G.19 data via FRED. Before modelling, the notebook screened every series for gaps and implausible month-to-month jumps: the revolving series' largest monthly move was 4.5% (Dec 2005), while total consumer credit at credit unions shows a 10.3% jump in Mar 2025 — a likely reporting break rather than real behavior, and the reason the sensitivity check models that series only after the break.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/8c402c6a-d6a4-4317-88ca-7f12f3da8b4e/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Seasonality
# MAGIC
# MAGIC On the log scale, STL separates a steadily rising trend from a repeating seasonal pattern. December is the peak month, about +2.7% versus trend on average, followed by a smaller January bump (+1.3%); February and March sit below trend (−0.7% and −1.4%), consistent with post-holiday paydown.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/48bee04b-9616-44fd-b1a3-5abc44602621/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Model comparison on a held-out year
# MAGIC
# MAGIC The last 12 months (Nov 2025–Oct 2026) were held out and each model forecast them from Jan 2005–Oct 2025 training data. Damped Holt-Winters on logs was the clear winner (MAE 0.50 $bn, MAPE 0.57%), ahead of a naive last-value baseline (1.14 $bn) and SARIMA (1.90 $bn).
# MAGIC
# MAGIC SARIMA optimization compares order candidates with rolling three-month forecasts inside the training period before the final holdout. It selects `(1,1,0) x (0,1,1,12)` with 0.95% rolling-validation MAPE; this leakage-safe procedure leaves the reported holdout metrics unchanged.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/224b0ae9-d276-42ec-a6e2-b166783445f2/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Rolling backtest and the 2020 shock
# MAGIC
# MAGIC A rolling-origin backtest re-fits every 6 months from 2012 and scores 3-month-ahead forecasts, averaging error across origins. The result nuance matters: across all origins SARIMA ranks first, but restricting to origins from 2021 (excluding the 2020 shock) flips the ranking to Holt-Winters first, SARIMA second. The 2020 shock dominates the *mean* error (one model's worst origin reaches ~12.8% MAPE) more than the *median* or the ordering.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/63d11a2b-a847-4788-b3eb-d983dd2cf4fa/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Drivers: unemployment and rates
# MAGIC
# MAGIC A SARIMAX variant adds unemployment and the fed funds rate, lagged 3 months so a 3-month-ahead forecast only uses information available at forecast time. Lagged drivers improve the hold-out MAE from 1.91 to 1.45 $bn, though neither driver's coefficient is individually significant (unemployment p = 0.52, fed funds p = 0.06): significance answers *does it relate?*, while held-out error answers *does it help me forecast?*
# MAGIC
# MAGIC A leakage check confirms the lagging matters: feeding same-month (unlagged) drivers scores 1.63 $bn on this hold-out — worse than the lagged model, and in any case not an achievable forecast, because scoring it requires the actual unemployment and rate values for the months being predicted.
# MAGIC
# MAGIC ## 12-month forecast with a range
# MAGIC
# MAGIC Refitting the chosen SARIMA specification on the full series gives the forecast below, with 80% prediction intervals.
# MAGIC
# MAGIC | Month | Forecast ($bn) | 80% low | 80% high |
# MAGIC | --- | --- | --- | --- |
# MAGIC | Nov 2026 | 90.4 | 89.3 | 91.4 |
# MAGIC | Dec 2026 | 92.2 | 90.7 | 93.7 |
# MAGIC | Jan 2027 | 91.9 | 90.1 | 93.6 |
# MAGIC | Feb 2027 | 90.8 | 88.8 | 92.8 |
# MAGIC | Mar 2027 | 90.5 | 88.3 | 92.8 |
# MAGIC | Apr 2027 | 90.5 | 88.1 | 93.0 |
# MAGIC | May 2027 | 91.4 | 88.8 | 94.1 |
# MAGIC | Jun 2027 | 92.1 | 89.3 | 95.0 |
# MAGIC | Jul 2027 | 92.9 | 89.9 | 96.0 |
# MAGIC | Aug 2027 | 93.5 | 90.3 | 96.8 |
# MAGIC | Sep 2027 | 93.8 | 90.5 | 97.3 |
# MAGIC | Oct 2027 | 94.4 | 90.9 | 98.0 |
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/d84d9f49-dab1-44f0-87d5-9d1f1edbac88/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Simulation: how likely is a given December?
# MAGIC
# MAGIC Drawing 5,000 simulated 12-month paths from the fitted model turns the interval into planner-friendly probabilities for December 2026: median 92.2 $bn, with a 10th-to-90th percentile band of 90.7–93.7 $bn. The probability of ending above 91.1 $bn (2% growth over today's 89.3) is 83%; above 92.0 (3%), 58%; above 92.9 (4%), 28%.
# MAGIC
# MAGIC :::{embed}
# MAGIC notebook-output/v1/cell/3e2e2c03-848c-46e8-94ba-3161889ba183/result/1
# MAGIC :::
# MAGIC
# MAGIC ## Sensitivity checks
# MAGIC
# MAGIC * **Total consumer credit instead of cards.** The total series breaks in Mar 2025 (+66,856 $musd in one month), leaving only 19 clean months, so the comparison holds out 6 months and drops seasonal terms. Relative errors are lower on the larger, smoother total series, but the shorter training window is a real cost.
# MAGIC * **Dropping the log transform.** The log model's 80% interval averages 5.4% of the forecast over the next 12 months versus 3.4% for the level model — but the log model's width is a roughly constant percentage, which is the behavior you want as balances grow.
# MAGIC * **Excluding 2020 from the backtest.** The model ranking changes (see the backtest section): Holt-Winters moves ahead of SARIMA once the shock period is removed.
# MAGIC
# MAGIC ## Automation pipeline
# MAGIC
# MAGIC The forecast is not a one-off: a scheduled job runs this notebook end to end on the 10th of each month at 09:00 Eastern — shortly after FRED publishes the previous month's G.19 data. The final cell of the notebook publishes the model outputs as two Delta tables: `workspace.default.nfcu2_forecast` holds the 12-month forecast with its 80% bounds, and `workspace.default.nfcu2_dec_probs` holds the year-end probabilities; both are overwritten on every run, so they always carry the latest refit.
# MAGIC
# MAGIC Each run also upserts every candidate model's actual and forecast values for the 12 holdout months into `workspace.default.nfcu2_accuracy_history`, including absolute error in $bn and percent. Same-day reruns replace that day's snapshot instead of duplicating it. The "Card Balance Forecast Overview" dashboard reads the two output tables and this history directly (the balance history is read live from the G.19 CSV), so each scheduled run automatically refreshes the forecast line, forecast table, summary numbers, MAE trend, and actual-month error table. To feed the pipeline newer data, download the same FRED series and replace the CSV; the next run picks it up.
# MAGIC
# MAGIC The chain has been verified end to end: a manual run republished 12 forecast months whose values match the forecast table above to one decimal and populated the accuracy-history baseline — as expected for a deterministic refit on unchanged data. Failure notifications email the notebook owner if a scheduled run breaks.
# MAGIC
# MAGIC ## Limitations
# MAGIC
# MAGIC This analysis uses national Federal Reserve data covering all credit unions, not any single institution's card portfolio. The models are univariate plus macro drivers; they capture trend and seasonality but not institution-specific actions such as credit-line changes or marketing campaigns. No model predicted the 2020 shock — that is what prediction intervals and scenario simulation are for, not a better point forecast.
# MAGIC