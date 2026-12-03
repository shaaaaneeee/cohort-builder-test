# Databricks notebook source
# MAGIC %md
# MAGIC # Synthetic data for the cohort-builder skill test
# MAGIC
# MAGIC Creates one flat table of **1,000 fake patients** in the column layout the skill expects.
# MAGIC The skill looks for these column names exactly:
# MAGIC
# MAGIC | Column | What it is |
# MAGIC |---|---|
# MAGIC | `patient_id` | Patient ID |
# MAGIC | `condition_vocab` | Coding system, always `ICD10CM` here |
# MAGIC | `condition_code` | ICD-10 diagnosis code |
# MAGIC | `age`, `sex` | Demographics |
# MAGIC | `hba1c_value` | HbA1c (%) |
# MAGIC | `systolic_bp` | Systolic BP (mmHg) |
# MAGIC | `ldl` | LDL cholesterol (mmol/L, Singapore units) |
# MAGIC | `bmi` | BMI |
# MAGIC | `egfr` | eGFR |
# MAGIC
# MAGIC All data is randomly generated (fixed seed 42, so every run gives the same table).
# MAGIC About 5% of HbA1c values are blank, to look a bit like real data.

# COMMAND ----------

dbutils.widgets.text("target_table", "workspace.default.cohort_test_patients", "Target table")
TARGET_TABLE = dbutils.widgets.get("target_table")

# COMMAND ----------

import numpy as np
import pandas as pd


def make_patients(n: int = 1000, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)

    # One primary diagnosis per patient (ICD-10-CM)
    codes = ["E11.9", "E11.65", "I10", "N18.3", "E78.5", "Z00.00"]
    # T2DM, T2DM with hyperglycaemia, hypertension, CKD stage 3, hyperlipidaemia, routine check-up
    probs = [0.35, 0.10, 0.20, 0.10, 0.15, 0.10]
    code = rng.choice(codes, size=n, p=probs)

    diabetic = np.isin(code, ["E11.9", "E11.65"])
    hypertensive = code == "I10"
    ckd = code == "N18.3"
    lipid = code == "E78.5"

    age = rng.integers(18, 91, size=n)
    sex = rng.choice(["M", "F"], size=n)

    hba1c = np.where(diabetic, rng.normal(7.8, 1.3, n), rng.normal(5.4, 0.4, n))
    hba1c = np.clip(hba1c, 4.0, 14.0).round(1)
    hba1c = np.where(rng.random(n) < 0.05, np.nan, hba1c)  # ~5% missing

    sbp = np.where(hypertensive, rng.normal(148, 14, n), rng.normal(124, 12, n))
    sbp = np.clip(sbp, 90, 210).round(0)

    ldl = np.where(lipid, rng.normal(165, 30, n), rng.normal(110, 25, n))
    ldl = (np.clip(ldl, 40, 300) / 38.67).round(1)  # mg/dL -> mmol/L (Singapore units)

    bmi = np.clip(rng.normal(26, 4.5, n), 15, 50).round(1)

    egfr = np.where(ckd, rng.uniform(30, 59.9, n), rng.normal(88, 14, n))
    egfr = np.clip(egfr, 10, 130).round(0)

    return pd.DataFrame({
        "patient_id": [f"P{i:05d}" for i in range(1, n + 1)],
        "condition_vocab": "ICD10CM",
        "condition_code": code,
        "age": age.astype(int),
        "sex": sex,
        "hba1c_value": hba1c,
        "systolic_bp": sbp,
        "ldl": ldl,
        "bmi": bmi,
        "egfr": egfr,
    })


pdf = make_patients()
display(pdf.head(10))

# COMMAND ----------

(spark.createDataFrame(pdf)
      .write.mode("overwrite")
      .option("overwriteSchema", "true")
      .saveAsTable(TARGET_TABLE))

print(f"Wrote {len(pdf)} rows to {TARGET_TABLE}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Expected answers (to check the skill against)
# MAGIC Run this cell and compare with the counts Genie reports.

# COMMAND ----------

dm = pdf["condition_code"].isin(["E11.9", "E11.65"])
print("Type 2 diabetes patients:", int(dm.sum()))
print("  HbA1c > 8.0  :", int((dm & (pdf["hba1c_value"] > 8.0)).sum()))
print("  HbA1c >= 9.0 :", int((dm & (pdf["hba1c_value"] >= 9.0)).sum()))
print("  HbA1c missing:", int((dm & pdf["hba1c_value"].isna()).sum()))
print("Hypertension (I10) with SBP >= 140:", int(((pdf["condition_code"] == "I10") & (pdf["systolic_bp"] >= 140)).sum()))
print("Hypertension (I10) with SBP >= 130:", int(((pdf["condition_code"] == "I10") & (pdf["systolic_bp"] >= 130)).sum()))
lip = pdf["condition_code"] == "E78.5"
for cut in (4.9, 4.1, 2.6, 1.8):
    print(f"Hyperlipidaemia (E78.5) with LDL >= {cut} mmol/L:", int((lip & (pdf["ldl"] >= cut)).sum()))
print("Type 2 diabetes with HbA1c > 7.0 :", int((dm & (pdf["hba1c_value"] > 7.0)).sum()))
print("Type 2 diabetes, BMI >= 27.5 / >= 37.5:", int((dm & (pdf["bmi"] >= 27.5)).sum()), "/", int((dm & (pdf["bmi"] >= 37.5)).sum()))
print("Women 65+ with type 2 diabetes:", int((dm & (pdf["sex"] == "F") & (pdf["age"] >= 65)).sum()))
