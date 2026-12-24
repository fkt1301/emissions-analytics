import os
import time
from datetime import datetime

import pandas as pd
import requests
from google.cloud import bigquery
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

PROJECT_ID = os.environ["GCP_PROJECT_ID"]
DATASET_RAW = os.environ.get("BQ_DATASET_RAW", "raw")
TABLE_NAME = "worldbank_indicators_raw"

INDICATORS = {
    "EG.FEC.RNEW.ZS": "renewable_energy_pct",
    "EG.ELC.RNEW.ZS": "renewable_electricity_pct",
    "EG.USE.PCAP.KG.OE": "energy_use_per_capita_kgoe",
    "EG.ELC.ACCS.ZS": "electricity_access_pct",
    "SP.URB.TOTL.IN.ZS": "urban_population_pct",
}

BASE_URL = "https://api.worldbank.org/v2/country/all/indicator"


def make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    return session


def fetch_indicator(
    session: requests.Session,
    indicator_code: str,
    column_name: str,
    date_range: str,
) -> pd.DataFrame:
    """Fetch all countries for one indicator for the given date range"""
    print(f"Fetching {indicator_code} ({column_name}) for {date_range}")
    rows = []
    page = 1

    while True:
        try:
            r = session.get(
                f"{BASE_URL}/{indicator_code}",
                params={
                    "format": "json",
                    "per_page": 1000,
                    "page": page,
                    "date": date_range,
                },
                timeout=120,
            )
            r.raise_for_status()
        except requests.exceptions.RetryError as e:
            print(f"  all retries exhausted on page {page}: {e}")
            raise

        data = r.json()

        if not isinstance(data, list) or len(data) < 2 or not data[1]:
            print(f"  no data on page {page}, stopping")
            break

        meta = data[0]
        records = data[1]

        for record in records:
            if record["value"] is not None and record["countryiso3code"]:
                rows.append(
                    {
                        "country_code": record["countryiso3code"],
                        "country_name": record["country"]["value"],
                        "year": int(record["date"]),
                        column_name: record["value"],
                    }
                )

        print(f"  page {page}/{meta['pages']} — {len(rows)} rows so far")
        time.sleep(1)

        if page >= meta["pages"]:
            break
        page += 1

    print(f"  done — {len(rows)} rows for {column_name}")
    return (
        pd.DataFrame(rows)
        if rows
        else pd.DataFrame(columns=["country_code", "country_name", "year", column_name])
    )


def extract(date_range: str) -> pd.DataFrame:
    """Fetch all indicators for the given date range"""
    session = make_session()
    dfs = []

    for indicator_code, column_name in INDICATORS.items():
        df = fetch_indicator(session, indicator_code, column_name, date_range)
        dfs.append(df)
        time.sleep(3)

    # stack all indicators, then collapse to one row per country/year
    return (
        pd.concat(dfs, ignore_index=True)
        .groupby(["country_code", "year"], as_index=False)
        .first()
    )


def transform(df: pd.DataFrame) -> pd.DataFrame:
    """Light cleaning"""
    df = df[df["country_code"].str.len() == 3].copy()
    df["_ingested_at"] = pd.Timestamp.now(tz="UTC")
    print(f"Total rows after transform: {len(df)}")
    return df


def load(df: pd.DataFrame) -> None:
    """Write to BigQuery raw dataset, replacing the table each run"""
    client = bigquery.Client(project=PROJECT_ID)
    table_id = f"{PROJECT_ID}.{DATASET_RAW}.{TABLE_NAME}"

    job_config = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        autodetect=True,
    )

    print(f"Loading to {table_id}")
    job = client.load_table_from_dataframe(df, table_id, job_config=job_config)
    job.result()

    table = client.get_table(table_id)
    print(f"Table now has {table.num_rows} rows")


def run():
    df = extract(f"1990:{datetime.now().year}")

    # we replace the whole table, so never do it with missing data
    missing = [c for c in INDICATORS.values() if c not in df or df[c].isna().all()]
    if missing:
        raise ValueError(f"No data returned for {missing}, keeping the existing data")

    load(transform(df))


if __name__ == "__main__":
    run()
