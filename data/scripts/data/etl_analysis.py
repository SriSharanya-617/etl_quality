#!/usr/bin/env python3
# etl_analysis.py
"""
Analysis script:
- Reads air_quality_data from Supabase via REST
- Computes KPI metrics:
  * City with highest average PM2.5
  * City with highest average severity_score
  * Percentage of High/Moderate/Low risk hours
  * Hour of day with worst AQI (highest avg pm2_5)
- City Pollution Trend Report: time -> pm2_5, pm10, ozone (per city)
- Saves CSVs to data/processed/
  - summary_metrics.csv
  - city_risk_distribution.csv
  - pollution_trends.csv
- Saves PNG plots to data/plots/
"""

import os
from pathlib import Path
import requests
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from dotenv import load_dotenv

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
SUPABASE_TABLE = os.getenv("SUPABASE_TABLE", "air_quality_data")

REST_URL = f"{SUPABASE_URL.rstrip('/')}/rest/v1/{SUPABASE_TABLE}"
HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}"
}

PROCESSED_DIR = Path("data/processed")
PLOTS_DIR = Path("data/plots")
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
PLOTS_DIR.mkdir(parents=True, exist_ok=True)


def fetch_all_from_supabase() -> pd.DataFrame:
    """Fetch all rows from Supabase table (may need pagination for large datasets)."""
    params = {"select": "*"}
    rows = []
    page = 0
    per_page = 1000  # PostgREST pagination, adjust if needed

    while True:
        # Use limit/offset style pagination
        params_page = {"select": "*", "limit": per_page, "offset": page * per_page}
        resp = requests.get(REST_URL, headers=HEADERS, params=params_page, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if not data:
            break
        rows.extend(data)
        if len(data) < per_page:
            break
        page += 1

    df = pd.DataFrame(rows)
    if df.empty:
        print("No rows fetched from Supabase.")
        return df

    # Parse types
    if "time" in df.columns:
        df["time"] = pd.to_datetime(df["time"], errors="coerce")
    numeric_cols = ["pm10", "pm2_5", "carbon_monoxide", "nitrogen_dioxide", "sulphur_dioxide", "ozone", "uv_index", "severity_score", "hour"]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    return df


def compute_kpis(df: pd.DataFrame) -> pd.DataFrame:
    """Compute KPI metrics summary and save to CSV."""
    metrics = {}

    # City with highest average PM2.5
    if "pm2_5" in df.columns:
        pm25_mean = df.groupby("city")["pm2_5"].mean().dropna()
        if not pm25_mean.empty:
            top_pm25_city = pm25_mean.idxmax()
            metrics["highest_avg_pm2_5_city"] = top_pm25_city
            metrics["highest_avg_pm2_5_value"] = pm25_mean.max()
        else:
            metrics["highest_avg_pm2_5_city"] = None

    # City with highest severity_score
    if "severity_score" in df.columns:
        sev_mean = df.groupby("city")["severity_score"].mean().dropna()
        if not sev_mean.empty:
            top_sev_city = sev_mean.idxmax()
            metrics["highest_avg_severity_city"] = top_sev_city
            metrics["highest_avg_severity_value"] = sev_mean.max()
        else:
            metrics["highest_avg_severity_city"] = None

    # Percentage of High/Moderate/Low risk hours (global)
    if "risk_flag" in df.columns:
        total = len(df)
        dist = df["risk_flag"].value_counts(dropna=True)
        pct_high = (dist.get("High Risk", 0) / total) * 100 if total > 0 else 0
        pct_mod = (dist.get("Moderate Risk", 0) / total) * 100 if total > 0 else 0
        pct_low = (dist.get("Low Risk", 0) / total) * 100 if total > 0 else 0
        metrics["pct_high_risk_hours"] = pct_high
        metrics["pct_moderate_risk_hours"] = pct_mod
        metrics["pct_low_risk_hours"] = pct_low
    else:
        metrics["pct_high_risk_hours"] = metrics["pct_moderate_risk_hours"] = metrics["pct_low_risk_hours"] = None

    # Hour of day with worst AQI (highest avg pm2_5)
    if "hour" in df.columns and "pm2_5" in df.columns:
        hour_mean = df.groupby("hour")["pm2_5"].mean().dropna()
        worst_hour = int(hour_mean.idxmax()) if not hour_mean.empty else None
        metrics["worst_aqi_hour"] = worst_hour

    # Convert metrics to DataFrame
    metrics_df = pd.DataFrame([metrics])
    metrics_df.to_csv(PROCESSED_DIR / "summary_metrics.csv", index=False)
    print("Saved summary_metrics.csv")
    return metrics_df


def city_risk_distribution(df: pd.DataFrame):
    """Per-city distribution of risk flags; save CSV."""
    if "risk_flag" not in df.columns:
        print("No risk_flag column found.")
        return None

    dist = (
        df.groupby(["city", "risk_flag"])
        .size()
        .reset_index(name="count")
    )
    # convert to percentages per city
    total_per_city = df.groupby("city").size().rename("total").reset_index()
    dist = dist.merge(total_per_city, on="city")
    dist["pct"] = (dist["count"] / dist["total"]) * 100
    dist.to_csv(PROCESSED_DIR / "city_risk_distribution.csv", index=False)
    print("Saved city_risk_distribution.csv")
    return dist


def pollution_trends(df: pd.DataFrame):
    """For each city: time -> pm2_5, pm10, ozone. Save consolidated CSV."""
    if df.empty:
        print("Empty DataFrame, skipping trends.")
        return None

    # Select relevant columns and sort
    cols = [c for c in ["city", "time", "pm2_5", "pm10", "ozone"] if c in df.columns]
    trends = df[cols].dropna(subset=["time"]).sort_values(["city", "time"])
    trends.to_csv(PROCESSED_DIR / "pollution_trends.csv", index=False)
    print("Saved pollution_trends.csv")
    return trends


def make_plots(df: pd.DataFrame):
    """Generate and save PNG plots: histogram, bar, line, scatter."""
    plt.switch_backend("Agg")  # headless

    # Histogram of PM2.5
    if "pm2_5" in df.columns:
        plt.figure(figsize=(8, 6))
        sns.histplot(df["pm2_5"].dropna(), bins=40)
        plt.title("Histogram of PM2.5")
        plt.xlabel("PM2.5")
        plt.ylabel("Count")
        plt.tight_layout()
        plt.savefig(PLOTS_DIR / "hist_pm2_5.png")
        plt.close()
        print("Saved hist_pm2_5.png")

    # Bar chart: risk flags per city
    if "risk_flag" in df.columns:
        plt.figure(figsize=(10, 6))
        order = df["city"].unique()
        sns.countplot(data=df, x="city", hue="risk_flag", order=order)
        plt.title("Risk Flag Distribution per City")
        plt.xlabel("City")
        plt.ylabel("Count")
        plt.xticks(rotation=45)
        plt.tight_layout()
        plt.savefig(PLOTS_DIR / "bar_risk_flags_per_city.png")
        plt.close()
        print("Saved bar_risk_flags_per_city.png")

    # Line chart: hourly PM2.5 trends (aggregate by hour across days)
    if "pm2_5" in df.columns and "hour" in df.columns:
        plt.figure(figsize=(10, 6))
        hourly = df.groupby(["city", "hour"])["pm2_5"].mean().reset_index()
        for city in hourly["city"].unique():
            sub = hourly[hourly["city"] == city]
            plt.plot(sub["hour"], sub["pm2_5"], marker="o", label=city)
        plt.title("Hourly Average PM2.5 by City")
        plt.xlabel("Hour of Day")
        plt.ylabel("Avg PM2.5")
        plt.legend()
        plt.tight_layout()
        plt.savefig(PLOTS_DIR / "line_hourly_pm2_5_trends.png")
        plt.close()
        print("Saved line_hourly_pm2_5_trends.png")

    # Scatter: severity_score vs pm2_5
    if "severity_score" in df.columns and "pm2_5" in df.columns:
        plt.figure(figsize=(8, 6))
        sns.scatterplot(data=df, x="pm2_5", y="severity_score", hue="city", alpha=0.7)
        plt.title("Severity Score vs PM2.5")
        plt.xlabel("PM2.5")
        plt.ylabel("Severity Score")
        plt.tight_layout()
        plt.savefig(PLOTS_DIR / "scatter_severity_vs_pm2_5.png")
        plt.close()
        print("Saved scatter_severity_vs_pm2_5.png")


def run_all():
    df = fetch_all_from_supabase()
    if df.empty:
        print("No data to analyze.")
        return

    metrics_df = compute_kpis(df)
    dist_df = city_risk_distribution(df)
    trends_df = pollution_trends(df)
    make_plots(df)
    print("Analysis complete. CSVs saved to data/processed and plots to data/plots.")


if __name__ == "__main__":
    run_all()
