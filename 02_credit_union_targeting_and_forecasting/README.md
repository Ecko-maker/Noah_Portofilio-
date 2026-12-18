# Project 2 — Credit-Union Analytics on Databricks: Member Targeting & Card Balance Forecasting

Two end-to-end Databricks projects that answer the two questions behind every credit-union campaign: **who should we reach**, and **how much should we expect?** Each project has a notebook, a published AI/BI dashboard, a long-form report, and a scheduled refresh pipeline (Lakeflow Job) with failure alerts. A third notebook adds an **AI layer**: a Microsoft Foundry model writes a monthly plain-English briefing, and a number checker blocks it if any figure is not in the source data.

> **Public data only.** This is a portfolio project built on public data (UCI Bank Marketing and Federal Reserve G.19 via FRED). It is not affiliated with Navy Federal Credit Union and does not use any institution's member data.

**Tools:** Python (pandas, scikit-learn, statsmodels), SQL, PySpark/Delta Lake (MERGE upserts), Databricks (Unity Catalog volumes, Delta tables, AI/BI dashboards, Lakeflow Jobs, secret scopes), Microsoft Foundry (formerly Azure AI Foundry) via `azure-ai-projects` and the Responses API

## Dashboards

Published Databricks AI/BI dashboards, refreshed monthly by the Lakeflow Jobs (screenshots; the live dashboards sit in a private workspace).

**Member targeting:** who says yes, and how well the model ranks members on later campaigns.

![Member Targeting Overview dashboard](dashboards/screenshots/member_targeting_dashboard.png)

**Card balance forecast:** actuals and the 12-month forecast, hold-out error by model, and December scenario odds.

![Card Balance Forecast Overview dashboard](dashboards/screenshots/card_balance_forecast_dashboard.png)

## Key results

**1. Member offer targeting** (who to reach)

| Result | Value |
| --- | --- |
| Leakage caught | Call duration alone gives AUC 0.818 but is only known after the call, so it was removed |
| Validation | Out-of-time: trained on earlier campaigns (6.4% yes rate), tested on later ones (30.8%) |
| Logistic regression (later period) | ROC AUC **0.748**, PR AUC **0.527** vs. a 0.308 random baseline; regularization and class weighting tuned with chronological cross-validation (selected C = 1.0, unweighted) |
| Gradient boosting (later period) | ROC AUC 0.631, PR AUC 0.426: tree models cannot extrapolate to unseen economic conditions |
| Strongest driver | A previous campaign success multiplies the odds of a yes by about **9.0** |
| Contact plan | At $5 per contact and $30 per yes, contacting the top **60%** is most profitable (about **$40,500**) |
| Campaign measurement | A randomized holdout needs about **3,835** members per group to detect a 10% → 12% lift |

**2. Card balance forecasting** (how much, and when)

| Result | Value |
| --- | --- |
| Data | Credit-union revolving credit, Jan 2005 – Oct 2026 (262 months, not seasonally adjusted) |
| Seasonality | December peak (+2.7% vs. trend), March low (−1.4%) |
| Best model on the held-out year | Damped Holt-Winters on logs: MAE **0.50 $bn** (MAPE 0.57%), vs. 1.14 naive and 1.90 SARIMA |
| SARIMA order selection | Chosen by rolling three-month validation inside the training period: (1,1,0) × (0,1,1,12), 0.95% validation MAPE |
| Rolling backtest | SARIMA ranks first across all origins; Holt-Winters first once the 2020 shock is excluded |
| December 2026 forecast | **92.2 $bn** (80% interval 90.7 – 93.7 $bn) |
| Interval check | The 80% interval covered 83% of actual months in the held-out year |

**3. AI monthly briefing** (so leaders can act without reading two dashboards)

| Piece | What it does |
| --- | --- |
| Grounded input | The model sees only a fact sheet built from the six published Delta tables |
| Number checker | Every number in the AI text must match a fact at the precision written; otherwise the AI text is **blocked** |
| Safe fallback | If Foundry is not configured, the call fails, or the text is blocked, a template briefing built from the same facts is published |
| Audit trail | Each run stores the published text, raw model text, status, rejected numbers and the facts in `nfcu_ai_briefing` |
| Self-test | Every run proves the checker accepts correct numbers and blocks an invented one |

Full write-ups: [`reports/member_offer_targeting_report.md`](reports/member_offer_targeting_report.md) and [`reports/card_balance_forecasting_report.md`](reports/card_balance_forecasting_report.md).

## Folder structure

```
02_credit_union_targeting_and_forecasting/
├── README.md
├── notebooks/
│   ├── NFCU_1_Member_Targeting_Regression.py
│   ├── NFCU_2_Credit_Union_Card_Forecasting.py
│   └── NFCU_3_AI_Monthly_Briefing.py
├── dashboards/
│   ├── member_targeting_overview.lvdash.json
│   └── card_balance_forecast_overview.lvdash.json
├── reports/
│   ├── member_offer_targeting_report.md
│   └── card_balance_forecasting_report.md
├── docs/
│   └── ai-monthly-briefing-microsoft-foundry.md
└── pipelines/
    ├── nfcu1_member_targeting_monthly_refresh.json
    ├── nfcu2_card_balance_forecast_monthly_refresh.json
    └── nfcu3_ai_monthly_briefing.json
```

| Folder | Contents |
| --- | --- |
| `notebooks/` | `NFCU_1_Member_Targeting_Regression.py`: offer targeting with leakage removal, out-of-time validation, logistic regression vs. gradient boosting, odds ratios, gains/lift, profit plan, campaign holdout sizing, and six robustness checks. `NFCU_2_Credit_Union_Card_Forecasting.py`: SARIMA / Holt-Winters forecasting of credit-union revolving credit, rolling backtest, lagged macro drivers, 12-month forecast with intervals, Monte Carlo simulation, and six robustness checks. `NFCU_3_AI_Monthly_Briefing.py`: builds a fact sheet from the published tables, asks a Microsoft Foundry model for a briefing, checks every number, and publishes the verified text or a safe template. |
| `dashboards/` | Published AI/BI dashboards (`*.lvdash.json`): **Member Targeting Overview** and **Card Balance Forecast Overview**. |
| `reports/` | Long-form reports exported from the notebooks' report cells. |
| `pipelines/` | Job definitions for the three monthly jobs (schedule, task, failure email alerts). |
| `docs/` | AI monthly briefing on Microsoft Foundry (formerly Azure AI Foundry) and Copilot Studio: platform comparison, decision guide and a governed pilot plan for adding AI agents to the analytics workflow. |

## Automation

Each notebook is run end to end by a monthly Lakeflow Job on the 10th of the month, Eastern time (NFCU_2 at 09:00, NFCU_1 at 10:00, NFCU_3 at 11:00). The publish cells write the outputs to Delta tables:

- `workspace.default.nfcu1_decile_gains`, `workspace.default.nfcu1_model_metrics`
- `workspace.default.nfcu2_forecast`, `workspace.default.nfcu2_dec_probs`
- `workspace.default.nfcu1_accuracy_history`: dated out-of-time ROC/PR AUC snapshots for both models
- `workspace.default.nfcu2_accuracy_history`: dated actual-vs-forecast values and errors for every candidate model
- `workspace.default.nfcu_ai_briefing`: the monthly AI briefing with its status (verified, blocked or fallback), shown at the bottom of both dashboards

The dashboards read these tables directly, so every scheduled run refreshes them automatically. Failed runs email the owner.

## Model monitoring

Each run appends a dated accuracy snapshot to the two `*_accuracy_history` tables using a Delta `MERGE`, so a same-day rerun updates that day's rows instead of duplicating them. Both dashboards chart the trend (out-of-time ROC AUC by refresh; average forecast MAE by refresh) next to a table of the latest errors, so a model that starts to degrade is visible without opening a notebook.

## Model optimization

- **NFCU_1:** logistic regularization strength and class weighting are tuned with `GridSearchCV` and `TimeSeriesSplit` inside the training period only; the later test period stays untouched for the final out-of-time score.
- **NFCU_2:** SARIMA orders are chosen by the lowest rolling three-month MAPE inside the training period instead of AIC alone; the final 12-month holdout stays untouched.

## How to run it on Databricks

1. **Upload the data.** Create a Unity Catalog volume `workspace.default.data` and upload the two CSV files (see *Data* below) so they sit at `/Volumes/workspace/default/data/`.
2. **Import the notebooks.** Workspace → Import → choose the two files in `notebooks/`.
3. **Run each notebook** on serverless compute. The first cell installs `statsmodels`; the publish cells create the six Delta tables above.
4. **Import the dashboards.** Dashboards → Create → Import dashboard from file → choose each file in `dashboards/`, then publish.
5. **Run the AI briefing** (`NFCU_3_AI_Monthly_Briefing.py`). It works without Azure (it publishes the template briefing with status `fallback`). To switch on Microsoft Foundry:
   1. In the [Foundry portal](https://ai.azure.com), create a project and deploy a small chat model (for example `gpt-4.1-mini`). Copy the project endpoint (`https://<resource>.services.ai.azure.com/api/projects/<project>`).
   2. In Microsoft Entra ID, create an app registration (service principal) with a client secret, and give it the **Foundry User** role (formerly "Azure AI User") on the Foundry resource.
   3. Store the five values in a Databricks secret scope with the Databricks CLI:
      ```bash
      databricks secrets create-scope foundry
      databricks secrets put-secret foundry project_endpoint
      databricks secrets put-secret foundry model_deployment
      databricks secrets put-secret foundry tenant_id
      databricks secrets put-secret foundry client_id
      databricks secrets put-secret foundry client_secret
      ```
   4. Re-run the notebook; the status should change to `verified`.
6. **Create the jobs** (optional). Use each file in `pipelines/` as the job definition, replacing `<your-email@example.com>` with your own address and the notebook path with your workspace path.

## Data

| File | Source |
| --- | --- |
| `bank_marketing.csv` | UCI Bank Marketing dataset ("bank-additional-full.csv"; Moro, Cortez & Rita, 2014), 41,188 calls, semicolon-separated: <https://archive.ics.uci.edu/dataset/222/bank+marketing> |
| `fred_credit_union_consumer_credit.csv` | Federal Reserve G.19 consumer credit at credit unions via FRED, monthly Jan 2005 – Oct 2026: series [REVOLNCU](https://fred.stlouisfed.org/series/REVOLNCU), [TOTALTCU](https://fred.stlouisfed.org/series/TOTALTCU), [UNRATE](https://fred.stlouisfed.org/series/UNRATE), [FEDFUNDS](https://fred.stlouisfed.org/series/FEDFUNDS). Columns: `date`, `revolving_credit_cu_musd`, `total_consumer_credit_cu_musd`, `unemployment_rate_pct`, `fed_funds_rate_pct`. |

## Limitations

- The targeting data comes from one Portuguese bank (2008 – 2010), so absolute rates and dollar figures are illustrative; the profit plan depends on the stated cost and value assumptions.
- The forecast uses national totals for all credit unions, not a single institution's card portfolio; no model predicted the 2020 shock, which is what the prediction intervals and simulation are for.
- The AI briefing checker verifies numbers, not reasoning or tone, so a person reviews the briefing before it leaves the team.
- Models capture association, not causation; measuring a campaign's real effect requires the randomized holdout described above.
