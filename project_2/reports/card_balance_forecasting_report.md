# Forecasting Credit-Union Card Balances

## Executive summary

* **The data** are monthly revolving credit balances owned by U.S. credit unions (not seasonally adjusted), Jan 2005–Oct 2026, 262 observations, from Federal Reserve G.19 via FRED.
* **Best single model** on a 12-month hold-out was damped Holt-Winters on logs (MAE 0.50 $bn), beating a naive baseline (1.14 $bn) and SARIMA (1.90 $bn).
* **The rolling backtest** tells a subtler story: across all origins SARIMA ranks first, but once 2020 is excluded Holt-Winters ranks first — the model choice depends on whether you weight shock periods.
* **The 12-month forecast** (Nov 2026–Oct 2027) rises from 90.4 to 94.4 $bn, with 80% intervals of roughly ±1–4 $bn.
* **December 2026**, the seasonal peak, is the key planning month: forecast 92.2 $bn (80% interval 90.7–93.7), and simulation puts an 83% chance of exceeding 91.1 $bn and a 28% chance of exceeding 92.9 $bn.
* **Uncertainty is honest**: on the held-out year the 80% interval covered 83% of actual months, close to its nominal target.

## Data and break check

The series is credit-union revolving credit (mostly cards) in $bn, not seasonally adjusted, drawn from Federal Reserve G.19 data via FRED. Before modelling, the notebook screened every series for gaps and implausible month-to-month jumps: the revolving series' largest monthly move was 4.5% (Dec 2005), while total consumer credit at credit unions shows a 10.3% jump in Mar 2025 — a likely reporting break rather than real behavior, and the reason the sensitivity check models that series only after the break.

## Seasonality

On the log scale, STL separates a steadily rising trend from a repeating seasonal pattern. December is the peak month, about +2.7% versus trend on average, followed by a smaller January bump (+1.3%); February and March sit below trend (−0.7% and −1.4%), consistent with post-holiday paydown.

## Model comparison on a held-out year

The last 12 months (Nov 2025–Oct 2026) were held out and each model forecast them from Jan 2005–Oct 2025 training data. Damped Holt-Winters on logs was the clear winner (MAE 0.50 $bn, MAPE 0.57%), ahead of a naive last-value baseline (1.14 $bn) and SARIMA (1.90 $bn).

SARIMA optimization compares order candidates with rolling three-month forecasts inside the training period before the final holdout. It selects `(1,1,0) x (0,1,1,12)` with 0.95% rolling-validation MAPE; this leakage-safe procedure leaves the reported holdout metrics unchanged.

## Rolling backtest and the 2020 shock

A rolling-origin backtest re-fits every 6 months from 2012 and scores 3-month-ahead forecasts, averaging error across origins. The result nuance matters: across all origins SARIMA ranks first, but restricting to origins from 2021 (excluding the 2020 shock) flips the ranking to Holt-Winters first, SARIMA second. The 2020 shock dominates the *mean* error (one model's worst origin reaches ~12.8% MAPE) more than the *median* or the ordering.

## Drivers: unemployment and rates

A SARIMAX variant adds unemployment and the fed funds rate, lagged 3 months so a 3-month-ahead forecast only uses information available at forecast time. Lagged drivers improve the hold-out MAE from 1.91 to 1.45 $bn, though neither driver's coefficient is individually significant (unemployment p = 0.52, fed funds p = 0.06): significance answers *does it relate?*, while held-out error answers *does it help me forecast?*

A leakage check confirms the lagging matters: feeding same-month (unlagged) drivers scores 1.63 $bn on this hold-out — worse than the lagged model, and in any case not an achievable forecast, because scoring it requires the actual unemployment and rate values for the months being predicted.

## 12-month forecast with a range

Refitting the chosen SARIMA specification on the full series gives the forecast below, with 80% prediction intervals.

| Month | Forecast ($bn) | 80% low | 80% high |
| --- | --- | --- | --- |
| Nov 2026 | 90.4 | 89.3 | 91.4 |
| Dec 2026 | 92.2 | 90.7 | 93.7 |
| Jan 2027 | 91.9 | 90.1 | 93.6 |
| Feb 2027 | 90.8 | 88.8 | 92.8 |
| Mar 2027 | 90.5 | 88.3 | 92.8 |
| Apr 2027 | 90.5 | 88.1 | 93.0 |
| May 2027 | 91.4 | 88.8 | 94.1 |
| Jun 2027 | 92.1 | 89.3 | 95.0 |
| Jul 2027 | 92.9 | 89.9 | 96.0 |
| Aug 2027 | 93.5 | 90.3 | 96.8 |
| Sep 2027 | 93.8 | 90.5 | 97.3 |
| Oct 2027 | 94.4 | 90.9 | 98.0 |

## Simulation: how likely is a given December?

Drawing 5,000 simulated 12-month paths from the fitted model turns the interval into planner-friendly probabilities for December 2026: median 92.2 $bn, with a 10th-to-90th percentile band of 90.7–93.7 $bn. The probability of ending above 91.1 $bn (2% growth over today's 89.3) is 83%; above 92.0 (3%), 58%; above 92.9 (4%), 28%.

## Sensitivity checks

* **Total consumer credit instead of cards.** The total series breaks in Mar 2025 (+66,856 $musd in one month), leaving only 19 clean months, so the comparison holds out 6 months and drops seasonal terms. Relative errors are lower on the larger, smoother total series, but the shorter training window is a real cost.
* **Dropping the log transform.** The log model's 80% interval averages 5.4% of the forecast over the next 12 months versus 3.4% for the level model — but the log model's width is a roughly constant percentage, which is the behavior you want as balances grow.
* **Excluding 2020 from the backtest.** The model ranking changes (see the backtest section): Holt-Winters moves ahead of SARIMA once the shock period is removed.

## Automation pipeline

The forecast is not a one-off: a scheduled job runs this notebook end to end on the 10th of each month at 09:00 Eastern — shortly after FRED publishes the previous month's G.19 data. The final cell of the notebook publishes the model outputs as two Delta tables: `workspace.default.nfcu2_forecast` holds the 12-month forecast with its 80% bounds, and `workspace.default.nfcu2_dec_probs` holds the year-end probabilities; both are overwritten on every run, so they always carry the latest refit.

Each run also upserts every candidate model's actual and forecast values for the 12 holdout months into `workspace.default.nfcu2_accuracy_history`, including absolute error in $bn and percent. Same-day reruns replace that day's snapshot instead of duplicating it. The "Card Balance Forecast Overview" dashboard reads the two output tables and this history directly (the balance history is read live from the G.19 CSV), so each scheduled run automatically refreshes the forecast line, forecast table, summary numbers, MAE trend, and actual-month error table. To feed the pipeline newer data, download the same FRED series and replace the CSV; the next run picks it up.

The chain has been verified end to end: a manual run republished 12 forecast months whose values match the forecast table above to one decimal and populated the accuracy-history baseline — as expected for a deterministic refit on unchanged data. Failure notifications email the notebook owner if a scheduled run breaks.

## Limitations

This analysis uses national Federal Reserve data covering all credit unions, not any single institution's card portfolio. The models are univariate plus macro drivers; they capture trend and seasonality but not institution-specific actions such as credit-line changes or marketing campaigns. No model predicted the 2020 shock — that is what prediction intervals and scenario simulation are for, not a better point forecast.
