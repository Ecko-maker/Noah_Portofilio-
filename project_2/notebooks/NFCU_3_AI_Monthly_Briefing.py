# Databricks notebook source
# MAGIC %md
# MAGIC # NFCU 3: AI monthly briefing with Microsoft Foundry, checked against the data
# MAGIC
# MAGIC **What this notebook does:** after NFCU 1 (who to contact) and NFCU 2 (how much card balances will grow) refresh their Delta tables each month, this notebook turns the numbers into a short plain-English briefing for marketing and finance leaders.
# MAGIC
# MAGIC **How it stays trustworthy:**
# MAGIC 1. **Grounded input.** The model only sees a small table of facts taken from the published Delta tables, with an instruction to use no other numbers.
# MAGIC 2. **Number checker.** Every number in the model's text is compared with those facts. If any number is not in the facts, the AI text is **blocked** and a plain template briefing (built directly from the facts) is published instead.
# MAGIC 3. **Audit trail.** Each run stores the published text, the raw model text, the status and any rejected numbers in `workspace.default.nfcu_ai_briefing`.
# MAGIC 4. **Never breaks the pipeline.** If Microsoft Foundry is not configured or the call fails, the template briefing is published and the run still succeeds.
# MAGIC
# MAGIC **Model platform:** Microsoft Foundry (formerly Azure AI Foundry), called through the `azure-ai-projects` SDK and the Responses API, signed in with a Microsoft Entra service principal whose secrets are stored in a Databricks secret scope.
# MAGIC
# MAGIC **Inputs:** `nfcu1_decile_gains`, `nfcu1_model_metrics`, `nfcu1_accuracy_history`, `nfcu2_forecast`, `nfcu2_dec_probs`, `nfcu2_accuracy_history` (all in `workspace.default`).

# COMMAND ----------

# DBTITLE 1,Install the Microsoft Foundry SDK
# MAGIC %pip install --quiet "azure-ai-projects>=2.3.0" azure-identity openai

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Settings
# MAGIC
# MAGIC Secrets live in the Databricks secret scope `foundry` (see the README for the setup commands). Nothing secret is written in this notebook.
# MAGIC
# MAGIC | Secret key | What it holds |
# MAGIC | --- | --- |
# MAGIC | `project_endpoint` | `https://<resource>.services.ai.azure.com/api/projects/<project>` |
# MAGIC | `model_deployment` | the model deployment name in the Foundry project, e.g. `gpt-4.1-mini` |
# MAGIC | `tenant_id`, `client_id`, `client_secret` | the Microsoft Entra service principal that is allowed to call the project |

# COMMAND ----------

# DBTITLE 1,Settings
import datetime as _dt
import json, re
import pandas as pd

CATALOG_SCHEMA = 'workspace.default'
BRIEFING_TABLE = f'{CATALOG_SCHEMA}.nfcu_ai_briefing'
SECRET_SCOPE = 'foundry'
PROMPT_VERSION = 'v1'
COST_PER_CONTACT, VALUE_PER_YES = 5.0, 30.0   # same assumptions as NFCU 1, Section 7
REFRESH_DATE = _dt.datetime.now(_dt.timezone.utc).date()

def get_secret(key):
    """Return a secret from the scope, or None when the scope or key is not set up."""
    try:
        return dbutils.secrets.get(scope=SECRET_SCOPE, key=key)
    except Exception:
        return None

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Collect the facts from the published tables
# MAGIC
# MAGIC The facts are the only numbers the model is allowed to use. Each fact is stored with the exact text the briefing should show (for example `92.2`), so the model copies numbers rather than calculating them.

# COMMAND ----------

# DBTITLE 1,Read the Delta tables
def read(name):
    return spark.table(f'{CATALOG_SCHEMA}.{name}').toPandas()

gains = read('nfcu1_decile_gains').sort_values('decile')
metrics = read('nfcu1_model_metrics')
acc1 = read('nfcu1_accuracy_history')
forecast = read('nfcu2_forecast').sort_values('month')
dec_probs = read('nfcu2_dec_probs')
acc2 = read('nfcu2_accuracy_history')

forecast['month'] = pd.to_datetime(forecast['month'])
print(f"Read {len(gains)} deciles, {len(metrics)} model scores, {len(forecast)} forecast months, "
      f"{len(dec_probs)} December probabilities, {acc1['refresh_date'].nunique()} + {acc2['refresh_date'].nunique()} monitoring snapshots")

# COMMAND ----------

# DBTITLE 1,Build the fact sheet
facts = {}   # name -> (display text, value used by the checker)

def add(name, display, value):
    facts[name] = (display, float(value))

# --- NFCU 1: who to contact ---
lr = metrics.set_index('model').loc['Logistic regression']
gb = metrics.set_index('model').loc['Gradient boosting']
add('lr_roc_auc', f"{lr.roc_auc:.3f}", round(lr.roc_auc, 3))
add('lr_pr_auc', f"{lr.pr_auc:.3f}", round(lr.pr_auc, 3))
add('gb_roc_auc', f"{gb.roc_auc:.3f}", round(gb.roc_auc, 3))
top = gains.iloc[0]
add('top_decile_yes_rate_pct', f"{top.yes_rate * 100:.0f}", round(top.yes_rate * 100))
add('top_decile_share_pct', '10', 10)   # 'the top 10% of the list'
add('top_decile_lift', f"{top.lift:.2f}", round(top.lift, 2))
best = gains.loc[gains['cumulative_profit'].idxmax()]
add('best_plan_contact_pct', f"{int(best.decile) * 10}", int(best.decile) * 10)
add('best_plan_profit_usd', f"{best.cumulative_profit:,.0f}", round(best.cumulative_profit))
add('best_plan_share_of_yes_pct', f"{best.cum_share_of_yes * 100:.0f}", round(best.cum_share_of_yes * 100))
add('break_even_yes_rate_pct', f"{COST_PER_CONTACT / VALUE_PER_YES * 100:.1f}", round(COST_PER_CONTACT / VALUE_PER_YES * 100, 1))
add('cost_per_contact_usd', f"{COST_PER_CONTACT:.0f}", COST_PER_CONTACT)
add('value_per_yes_usd', f"{VALUE_PER_YES:.0f}", VALUE_PER_YES)

# --- NFCU 2: how much and when ---
nxt = forecast.iloc[0]
dec = forecast[forecast['month'].dt.month == 12].iloc[0]
last = forecast.iloc[-1]
add('next_month_forecast_bn', f"{nxt.forecast_bn:.1f}", round(nxt.forecast_bn, 1))
add('december_forecast_bn', f"{dec.forecast_bn:.1f}", round(dec.forecast_bn, 1))
add('december_low80_bn', f"{dec.low80_bn:.1f}", round(dec.low80_bn, 1))
add('december_high80_bn', f"{dec.high80_bn:.1f}", round(dec.high80_bn, 1))
add('horizon_end_forecast_bn', f"{last.forecast_bn:.1f}", round(last.forecast_bn, 1))
add('interval_level_pct', '80', 80)
for i, row in dec_probs.reset_index(drop=True).iterrows():
    m = re.match(r'Above ([\d.]+) \(\+(\d+)%\)', row['threshold'])
    add(f'december_above_{m.group(2)}pct_threshold_bn', m.group(1), float(m.group(1)))
    add(f'december_above_{m.group(2)}pct_growth_pct', m.group(2), int(m.group(2)))
    add(f'december_above_{m.group(2)}pct_probability_pct', f"{row.probability * 100:.0f}", round(row.probability * 100))

# --- Monitoring: is accuracy holding up? ---
lr_hist = acc1[acc1['model'] == 'Logistic regression'].sort_values('refresh_date')
add('monitoring_refreshes', f"{len(lr_hist)}", len(lr_hist))
if len(lr_hist) >= 2:
    change = lr_hist['roc_auc'].iloc[-1] - lr_hist['roc_auc'].iloc[-2]
    add('lr_roc_auc_change_vs_last_refresh', f"{change:+.3f}", round(change, 3))
latest2 = acc2[acc2['refresh_date'] == acc2['refresh_date'].max()]
mae = latest2.groupby('model')['absolute_error_bn'].mean().sort_values()
add('best_forecast_model_mae_bn', f"{mae.iloc[0]:.2f}", round(mae.iloc[0], 2))
best_forecast_model = mae.index[0]

dates = {
    'refresh_date': str(REFRESH_DATE),
    'next_month': nxt.month.strftime('%B %Y'),
    'december_month': dec.month.strftime('%B %Y'),
    'horizon_end_month': last.month.strftime('%B %Y'),
    'best_forecast_model': best_forecast_model,
}
fact_sheet = pd.DataFrame([(k, v[0]) for k, v in facts.items()], columns=['fact', 'value'])
display(fact_sheet)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. The number checker
# MAGIC
# MAGIC The checker pulls every number out of a briefing and accepts it only if it matches a fact **at the precision it is written**. For example `92.2` matches a fact of 92.16, and `57%` matches a yes rate of 57.2%. Years and the month names in the date fields are allowed because they come from the same tables. Anything else, such as an invented percentage or a miscalculated total, is rejected.
# MAGIC
# MAGIC The checker cannot judge wording, so the prompt also forbids advice that is not in the facts, and a person still reviews the briefing before it is sent outside the team.

# COMMAND ----------

# DBTITLE 1,Number checker
NUMBER = re.compile(r'(?<![\w.])[-+−]?\$?\d[\d,]*(?:\.\d+)?')

def allowed_values():
    vals = [v for _, v in facts.values()]
    years = {int(s[-4:]) for s in dates.values() if s[-4:].isdigit()}
    return vals, years

def check_numbers(text):
    """Return the list of numbers in `text` that do not match any fact."""
    vals, years = allowed_values()
    text = re.sub(r'\b\d{4}-\d{2}-\d{2}\b', ' ', text)   # ISO dates such as the refresh date are not facts to check
    rejected = []
    for raw in NUMBER.findall(text):
        clean = raw.replace('$', '').replace(',', '').replace('−', '-').lstrip('+')
        x = float(clean)
        if '.' not in clean and int(abs(x)) in years:
            continue
        decimals = len(clean.split('.')[1]) if '.' in clean else 0
        tolerance = 0.5 * 10 ** (-decimals) + 1e-9
        if not any(abs(abs(x) - abs(v)) <= tolerance for v in vals):
            rejected.append(raw)
    return rejected

# Self-test on every run: a correct sentence passes, an invented number is caught.
good = f"December is forecast at {facts['december_forecast_bn'][0]} $bn ({facts['interval_level_pct'][0]}% range {facts['december_low80_bn'][0]}–{facts['december_high80_bn'][0]})."
bad = good + " Contacting everyone would add $250,000."
assert check_numbers(good) == [], check_numbers(good)
assert check_numbers(bad) == ['$250,000'], check_numbers(bad)
print('Checker self-test passed: correct numbers accepted, invented number blocked.')

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Template briefing (the safe fallback)
# MAGIC
# MAGIC Built directly from the fact sheet, so it always passes the checker. It is published when Foundry is not configured, the call fails, or the AI text is blocked.

# COMMAND ----------

# DBTITLE 1,Template briefing
f = {k: v[0] for k, v in facts.items()}
p3 = f.get('december_above_3pct_probability_pct')
template_briefing = "\n".join([
    f"Monthly analytics briefing, refreshed {dates['refresh_date']}",
    f"- Who to contact: the response model ranks members with ROC AUC {f['lr_roc_auc']} on later campaigns. "
    f"The top tenth of the list says yes {f['top_decile_yes_rate_pct']}% of the time ({f['top_decile_lift']}x the average).",
    f"- Contact plan: at ${f['cost_per_contact_usd']} per contact and ${f['value_per_yes_usd']} per yes, contacting the top "
    f"{f['best_plan_contact_pct']}% is most profitable (about ${f['best_plan_profit_usd']}) and reaches {f['best_plan_share_of_yes_pct']}% of likely responders.",
    f"- Card balances: {dates['december_month']} is forecast at {f['december_forecast_bn']} $bn "
    f"({f['interval_level_pct']}% range {f['december_low80_bn']} to {f['december_high80_bn']} $bn)"
    + (f", with a {p3}% chance of growing at least 3% from today." if p3 else "."),
    f"- Model health: {f['monitoring_refreshes']} monitoring snapshot(s) stored; the best forecast model on the latest holdout "
    f"({dates['best_forecast_model']}) is off by {f['best_forecast_model_mae_bn']} $bn on average.",
    "- Caveat: built on public data; figures are illustrative, and the contact plan depends on the cost and value assumptions.",
])
assert check_numbers(template_briefing) == [], check_numbers(template_briefing)
print(template_briefing)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. Ask Microsoft Foundry for the briefing
# MAGIC
# MAGIC The prompt gives the model the fact sheet as JSON and strict rules. The call uses the Responses API through the OpenAI client that `AIProjectClient.get_openai_client()` returns.

# COMMAND ----------

# DBTITLE 1,Call the Foundry model
INSTRUCTIONS = """You write a monthly analytics briefing for credit-union marketing and finance leaders.
Rules:
- Use ONLY the numbers in the FACTS JSON, written exactly as given. Do not calculate, round differently, or add any other number.
- 5 bullet points, under 160 words in total, plain English, no jargon such as AUC without a short explanation.
- Cover: who to contact, the contact plan and its value, the card balance outlook for December with its range and probability, model health, and one caveat that the data are public and figures illustrative.
- Do not give advice that does not follow directly from the facts."""

def call_foundry(prompt_facts):
    endpoint, deployment = get_secret('project_endpoint'), get_secret('model_deployment')
    tenant, client_id, client_secret = get_secret('tenant_id'), get_secret('client_id'), get_secret('client_secret')
    if not all([endpoint, deployment, tenant, client_id, client_secret]):
        return None, None, 'Foundry secrets not configured'
    try:
        from azure.identity import ClientSecretCredential
        from azure.ai.projects import AIProjectClient
        credential = ClientSecretCredential(tenant, client_id, client_secret)
        with AIProjectClient(endpoint=endpoint, credential=credential) as project:
            with project.get_openai_client() as client:
                response = client.responses.create(
                    model=deployment,
                    instructions=INSTRUCTIONS,
                    input='FACTS = ' + json.dumps(prompt_facts, indent=1),
                    temperature=0.2,
                )
        return response.output_text.strip(), deployment, None
    except Exception as e:   # never fail the monthly job because of the AI step
        return None, deployment, f'{type(e).__name__}: {e}'[:500]

prompt_facts = {**{k: v[0] for k, v in facts.items()}, **dates}
model_text, deployment, error = call_foundry(prompt_facts)
print('Foundry call:', 'OK' if model_text else f'skipped ({error})')

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. Check, choose and publish

# COMMAND ----------

# DBTITLE 1,Verify and publish the briefing
if model_text:
    rejected = check_numbers(model_text)
    if rejected:
        status, source, published = 'blocked', 'template', template_briefing
    else:
        status, source, published = 'verified', 'foundry', model_text
else:
    rejected, status, source, published = [], 'fallback', 'template', template_briefing

record = pd.DataFrame([{
    'refresh_date': REFRESH_DATE,
    'status': status,                      # verified | blocked | fallback
    'source': source,                      # foundry | template
    'briefing': published,
    'rejected_numbers': ', '.join(rejected),
    'model_text': model_text or '',
    'model_deployment': deployment or '',
    'error': error or '',
    'prompt_version': PROMPT_VERSION,
    'facts_json': json.dumps(prompt_facts),
}])

from delta.tables import DeltaTable
briefing_df = spark.createDataFrame(record)
if spark.catalog.tableExists(BRIEFING_TABLE):   # same-day reruns replace that day's briefing
    (DeltaTable.forName(spark, BRIEFING_TABLE).alias('t')
        .merge(briefing_df.alias('s'), 't.refresh_date = s.refresh_date')
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
        .execute())
else:
    briefing_df.write.mode('overwrite').saveAsTable(BRIEFING_TABLE)

print(f"Status: {status} | source: {source}" + (f" | rejected numbers: {', '.join(rejected)}" if rejected else ''))
print(f"Saved to {BRIEFING_TABLE}\n")
print(published)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. What this adds
# MAGIC
# MAGIC - **From numbers to a decision-ready summary:** leaders get five plain sentences each month instead of two dashboards and two reports.
# MAGIC - **Guardrails a regulated institution needs:** grounded input, an automatic number check, a safe fallback, and a stored audit trail of what the model wrote and why it was or was not published.
# MAGIC - **Cheap and contained:** one short model call per month, credentials in a secret scope, and the dashboard shows the published briefing with its status.
# MAGIC
# MAGIC **Limits:** the checker verifies numbers, not reasoning or tone, so the briefing is reviewed by a person before it leaves the team. The underlying data are public (UCI Bank Marketing and Federal Reserve G.19), so the figures are illustrative.
