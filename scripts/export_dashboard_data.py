"""Export real dataset and model artifacts for the dashboard.

History comes from dataset/features_master_unscaled.csv (physical units).
Post-origin observations come from dataset/data_oni/oni.csv (NOAA CPC ONI).
Projections start from --origin (default: 2026-01, so Feb/Mar NOAA ONI
validate the projection out-of-sample).
Model metrics and test predictions come from model/ artifacts.
Writes frontend/src/data/realData.js. No mock values.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "frontend" / "src" / "data" / "realData.js"
DEFAULT_FORECAST_ORIGIN = "2026-01"

REGION_KEYS = {
    "nino34": "sst_nino34",
    "karimata": "sst_karimata",
    "makassar": "sst_makassar",
    "jawa": "sst_jawa",
    "maluku": "sst_maluku",
}

PHASE_NAMES = {0: "La Nina", 1: "Netral", 2: "El Nino"}


class DotDict(dict):
    """Dictionary supporting attribute access for nested keys."""

    def __getattr__(self, key: str) -> Any:
        try:
            val = self[key]
            if isinstance(val, dict):
                return DotDict(val)
            return val
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key: str, value: Any) -> None:
        self[key] = value


def phase(value: float) -> str:
    """Classify phase using the NOAA CPC boundaries (+/-0.5 inclusive)."""
    if value >= 0.5:
        return "El Nino"
    if value <= -0.5:
        return "La Nina"
    return "Netral"


def display_value(value: float, digits: int = 3) -> float:
    """Round for display without stepping across the +/-0.5 phase boundary.

    A prediction of -0.4999486 must not be shown as -0.50: the phase label would
    then disagree with the number on screen. Boundary-adjacent values keep extra
    digits instead.
    """
    shown = round(value, digits)
    while shown in (0.5, -0.5) and shown != value and digits < 8:
        digits += 1
        shown = round(value, digits)
    return shown


def split_for(date: pd.Timestamp) -> str:
    if date < pd.Timestamp("2022-01-01"):
        return "train"
    if date < pd.Timestamp("2024-01-01"):
        return "val"
    return "test"


def load_manifest(root: Path | str = ROOT) -> DotDict:
    p = Path(root) / "model" / "model_manifest.json"
    if not p.exists():
        sys.stderr.write(
            json.dumps({"error": "ARTIFACT_MISSING", "detail": f"{p} not found", "exit_code": 1})
            + "\n"
        )
        sys.exit(1)
    return DotDict(json.loads(p.read_text(encoding="utf-8")))


def load_metrics(horizon: int, root: Path | str = ROOT) -> DotDict:
    p = Path(root) / "model" / f"enso_ensemble_{horizon}m" / f"metrics_horizon_{horizon}m.json"
    if not p.exists():
        sys.stderr.write(
            json.dumps({"error": "ARTIFACT_MISSING", "detail": f"{p} not found", "exit_code": 1})
            + "\n"
        )
        sys.exit(1)
    return DotDict(json.loads(p.read_text(encoding="utf-8")))


def load_history(root: Path | str = ROOT) -> list[dict[str, Any]]:
    p = Path(root) / "dataset" / "features_master_unscaled.csv"
    if not p.exists():
        sys.stderr.write(
            json.dumps({"error": "ARTIFACT_MISSING", "detail": f"{p} not found", "exit_code": 1})
            + "\n"
        )
        sys.exit(1)
    master = pd.read_csv(p)
    required = ["time", "oni_anom", "soi", "dmi"]
    for col in required:
        if col not in master.columns:
            sys.stderr.write(
                json.dumps(
                    {
                        "error": "SCHEMA_MISMATCH",
                        "detail": f"Column {col} missing from {p}",
                        "exit_code": 2,
                    }
                )
                + "\n"
            )
            sys.exit(2)
    master["time"] = pd.to_datetime(master["time"])
    master = master.sort_values("time").reset_index(drop=True)
    master["month"] = master["time"].dt.month

    # Use a fixed pre-current-year baseline so the latest months do not
    # contribute to their own seasonal climatology.
    baseline_year = int(master["time"].dt.year.max()) - 1
    baseline = master[master["time"].dt.year <= baseline_year]
    for key, column in REGION_KEYS.items():
        if column not in master.columns:
            sys.stderr.write(
                json.dumps(
                    {
                        "error": "SCHEMA_MISMATCH",
                        "detail": f"Column {column} missing from {p}",
                        "exit_code": 2,
                    }
                )
                + "\n"
            )
            sys.exit(2)
        climatology = baseline.groupby("month")[column].mean()
        master[f"anom_{key}"] = master[column] - master["month"].map(climatology)

    history = []
    for _, row in master.iterrows():
        history.append(
            {
                "period": row["time"].strftime("%Y-%m"),
                "date": row["time"].strftime("%Y-%m"),
                "oni": round(float(row["oni_anom"]), 3),
                "oni_anom": round(float(row["oni_anom"]), 3),
                "soi": round(float(row["soi"]), 3),
                "dmi": round(float(row["dmi"]), 3),
                "sst": {
                    key: round(float(row[column]), 3)
                    for key, column in REGION_KEYS.items()
                },
                "sstAnom": {
                    key: round(float(row[f"anom_{key}"]), 3)
                    for key in REGION_KEYS
                },
                "split": split_for(row["time"]),
            }
        )
    return history


def load_predictions(horizon: int, root: Path | str = ROOT) -> list[dict[str, Any]]:
    """Return test predictions with target-month labels and origin persistence."""
    root_p = Path(root)
    csv_p = root_p / "model" / f"enso_ensemble_{horizon}m" / f"test_predictions_horizon_{horizon}m.csv"
    if not csv_p.exists():
        sys.stderr.write(
            json.dumps({"error": "ARTIFACT_MISSING", "detail": f"{csv_p} not found", "exit_code": 1})
            + "\n"
        )
        sys.exit(1)

    pred_df = pd.read_csv(csv_p, parse_dates=["time"])

    master_p = root_p / "dataset" / "features_master_unscaled.csv"
    if not master_p.exists():
        sys.stderr.write(
            json.dumps(
                {"error": "ARTIFACT_MISSING", "detail": f"{master_p} not found", "exit_code": 1}
            )
            + "\n"
        )
        sys.exit(1)
    master = pd.read_csv(master_p, parse_dates=["time"]).sort_values("time")
    oni_by_period = {
        row["time"].strftime("%Y-%m"): float(row["oni_anom"]) for _, row in master.iterrows()
    }

    rows = []
    for _, row in pred_df.iterrows():
        origin = row["time"].strftime("%Y-%m")
        target = (row["time"] + pd.DateOffset(months=horizon)).strftime("%Y-%m")
        if origin not in oni_by_period:
            raise ValueError(f"missing origin ONI for {origin}")
        actual_oni = float(row[f"actual_oni_lead_{horizon}m"])
        predicted_phase_raw = row.get(f"predicted_phase_lead_{horizon}m")
        rows.append(
            {
                "period": target,
                "origin": origin,
                "target": target,
                "actual_oni": round(actual_oni, 3),
                "actual_phase": phase(actual_oni),
                "predicted_phase": (
                    PHASE_NAMES.get(int(predicted_phase_raw), str(predicted_phase_raw))
                    if pd.notna(predicted_phase_raw)
                    else None
                ),
                "lstm_oni": round(float(row[f"lstm_oni_lead_{horizon}m"]), 3),
                "persistence_oni": round(oni_by_period[origin], 3),
            }
        )
    return rows


def latest_forecast(
    horizon: int,
    root: Path | str = ROOT,
    origin: str | None = None,
) -> float | None:
    """Run the saved LSTM on the 12-month window ending at ``origin``.

    The feature splits are already model-ready. When ``origin`` is omitted the
    window ends at the latest dataset month; when supplied it must match an
    available feature row (YYYY-MM or YYYY-MM-DD). For the 1/3/6-month
    artifacts this reproduces the saved test prediction at the same origin.
    """
    import importlib
    import joblib
    import numpy as np
    import torch

    root_p = Path(root)
    model_dir = root_p / "model" / f"enso_ensemble_{horizon}m"
    checkpoint_p = model_dir / f"lstm_horizon_{horizon}m.pt"
    feature_scaler_p = model_dir / f"feature_scaler_horizon_{horizon}m.joblib"
    target_scaler_p = model_dir / f"target_scaler_horizon_{horizon}m.joblib"
    for path in (checkpoint_p, feature_scaler_p, target_scaler_p):
        if not path.exists():
            raise FileNotFoundError(path)

    feature_paths = [
        root_p / "dataset" / name
        for name in ("train_features.csv", "val_features.csv", "test_features.csv")
    ]
    existing_paths = [path for path in feature_paths if path.exists()]
    if not existing_paths:
        raise FileNotFoundError(feature_paths[0])

    checkpoint = torch.load(checkpoint_p, map_location="cpu", weights_only=False)
    feature_columns = list(checkpoint["feature_columns"])
    window = int(checkpoint["window"])

    frames = [pd.read_csv(path) for path in existing_paths]
    frame = pd.concat(frames, ignore_index=True)
    frame["time"] = pd.to_datetime(frame["time"])
    frame = frame.sort_values("time").drop_duplicates("time", keep="last")
    if origin is not None:
        origin_dt = pd.Timestamp(origin)
        frame = frame[frame["time"] <= origin_dt].reset_index(drop=True)
        if frame.empty or frame["time"].iloc[-1].normalize() != origin_dt.normalize():
            raise ValueError(
                f"forecast origin {origin_dt:%Y-%m} is not available in the feature data"
            )
    if len(frame) < window:
        raise ValueError(f"not enough feature rows for a {window}-month window")

    missing = [column for column in feature_columns if column not in frame.columns]
    if missing:
        raise ValueError(f"feature data are missing columns: {missing}")

    feature_scaler = joblib.load(feature_scaler_p)
    target_scaler = joblib.load(target_scaler_p)

    sys.path.insert(0, str(root_p))
    lstm_module = importlib.import_module("src.ml.2lstm")
    model = lstm_module.CausalLSTM(
        len(feature_columns),
        int(checkpoint["hidden_size"]),
        dropout=0.1,
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()

    latest = frame[feature_columns].tail(window)
    scaled = feature_scaler.transform(latest).astype(np.float32)
    with torch.no_grad():
        prediction = model(torch.from_numpy(scaled).unsqueeze(0)).numpy().reshape(-1, 1)
    return round(float(target_scaler.inverse_transform(prediction)[0, 0]), 6)


def generate_data(
    horizons: list[int],
    root: Path = ROOT,
    forecast_origin: str | None = DEFAULT_FORECAST_ORIGIN,
) -> dict[str, Any]:
    history = load_history(root)
    manifest = load_manifest(root)
    oni_by_period = {point["date"]: point["oni"] for point in history}

    latest = history[-1]
    previous = history[-2]
    if forecast_origin is None or forecast_origin == "latest":
        origin_point = latest
    else:
        origin_label = pd.Timestamp(forecast_origin).strftime("%Y-%m")
        matches = [point for point in history if point["date"] == origin_label]
        if not matches:
            raise ValueError(
                f"forecast origin {origin_label} is outside the feature history "
                f"({history[0]['date']} to {latest['date']})"
            )
        origin_point = matches[0]
    origin_dt = pd.Timestamp(origin_point["date"] + "-01")
    context_history = [point for point in history if point["date"] <= origin_point["date"]]

    regions = [
        {"id": "nino34", "name": "Pasifik Niño 3.4", "key": "nino34"},
        {"id": "makassar", "name": "Selat Makassar", "key": "makassar"},
        {"id": "karimata", "name": "Selat Karimata", "key": "karimata"},
        {"id": "jawa", "name": "Selatan Jawa", "key": "jawa"},
        {"id": "maluku", "name": "Maluku-Papua", "key": "maluku"},
    ]
    for region in regions:
        region["sst"] = latest["sst"][region["key"]]
        region["anomaly"] = latest["sstAnom"][region["key"]]

    domain_anomalies = [
        {"id": "nino34", "label": "Pasifik Niño 3.4", "value": latest["sstAnom"]["nino34"], "unit": "°C"},
        {"id": "karimata", "label": "Selat Karimata", "value": latest["sstAnom"]["karimata"], "unit": "°C"},
        {"id": "makassar", "label": "Selat Makassar", "value": latest["sstAnom"]["makassar"], "unit": "°C"},
        {"id": "jawa", "label": "Selatan Jawa", "value": latest["sstAnom"]["jawa"], "unit": "°C"},
        {"id": "maluku", "label": "Maluku-Papua", "value": latest["sstAnom"]["maluku"], "unit": "°C"},
    ]

    counts = {
        "elNino": sum(1 for point in history if point["oni"] >= 0.5),
        "netral": sum(1 for point in history if -0.5 < point["oni"] < 0.5),
        "laNina": sum(1 for point in history if point["oni"] <= -0.5),
    }
    warmest = max(history, key=lambda point: point["oni"])
    coldest = min(history, key=lambda point: point["oni"])
    warmest_region = max(regions, key=lambda region: region["anomaly"])

    metrics: dict[str, Any] = {}
    test_predictions: dict[str, Any] = {}
    derived: dict[str, Any] = {}

    for horizon in horizons:
        m = load_metrics(horizon, root)
        metrics[str(horizon)] = m

        predictions = pd.read_csv(
            root / "model" / f"enso_ensemble_{horizon}m" / f"test_predictions_horizon_{horizon}m.csv",
            parse_dates=["time"],
        )
        actual = predictions[f"actual_oni_lead_{horizon}m"].to_numpy()
        forecast = predictions[f"lstm_oni_lead_{horizon}m"].to_numpy()

        # Persistence forecast for lead h is the ONI anomaly at the forecast
        # origin. The old implementation compared consecutive target values,
        # which is only correct for h=1.
        origins = predictions["time"].dt.strftime("%Y-%m").tolist()
        missing_origins = [origin for origin in origins if origin not in oni_by_period]
        if missing_origins:
            raise ValueError(
                f"cannot compute persistence for {horizon}m; missing origin ONI: {missing_origins}"
            )
        persistence_errors = [
            abs(float(observed) - oni_by_period[origin])
            for observed, origin in zip(actual, origins)
        ]
        derived[str(horizon)] = {
            "kmrvMae": round(float(abs(actual - forecast).mean()), 3),
            "persistenceMae": round(sum(persistence_errors) / len(persistence_errors), 3)
            if persistence_errors
            else None,
            "samples": int(len(actual)),
        }
        test_predictions[str(horizon)] = [
            {
                "date": row["time"].strftime("%Y-%m-%d"),
                "origin_date": row["time"].strftime("%Y-%m-%d"),
                "target_date": (row["time"] + pd.DateOffset(months=horizon)).strftime("%Y-%m-%d"),
                "actual_oni": round(float(row[f"actual_oni_lead_{horizon}m"]), 3),
                "lstm_oni": round(float(row[f"lstm_oni_lead_{horizon}m"]), 3),
                "actual_phase": int(row[f"actual_phase_lead_{horizon}m"]),
                "predicted_phase": int(row[f"predicted_phase_lead_{horizon}m"]),
            }
            for _, row in predictions.iterrows()
        ]

    # Phase counts per year (dynamic based on history)
    years = sorted({int(h["date"].split("-")[0]) for h in history})
    annual_phases = []
    for y in years:
        y_rows = [h for h in history if h["date"].startswith(str(y))]
        netral = sum(1 for h in y_rows if -0.5 < h["oni"] < 0.5)
        el_nino = sum(1 for h in y_rows if h["oni"] >= 0.5)
        la_nina = sum(1 for h in y_rows if h["oni"] <= -0.5)
        annual_phases.append({
            "year": y,
            "netral": netral,
            "elNino": el_nino,
            "laNina": la_nina,
            "total": len(y_rows),
        })

    # Heatmap ONI (by 12 months)
    heatmap = []
    for y in years:
        row_months = []
        for m_idx in range(1, 13):
            d_str = f"{y:04d}-{m_idx:02d}"
            match = [h for h in history if h["date"] == d_str]
            row_months.append({
                "month": m_idx,
                "date": d_str,
                "value": match[0]["oni"] if match else None,
            })
        heatmap.append({"year": y, "months": row_months})

    # Load NOAA ONI observation mapping for actual values in future projection window
    oni_csv_p = root / "dataset" / "data_oni" / "oni.csv"
    oni_obs_map: dict[tuple[int, int], float] = {}
    if oni_csv_p.exists():
        oni_raw = pd.read_csv(oni_csv_p)
        season_to_month = {
            "DJF": 1, "JFM": 2, "FMA": 3, "MAM": 4, "AMJ": 5, "MJJ": 6,
            "JJA": 7, "JAS": 8, "ASO": 9, "SON": 10, "OND": 11, "NDJ": 12
        }
        for _, r in oni_raw.iterrows():
            if str(r.get("YR", "")).isdigit():
                m_num = season_to_month.get(str(r.get("SEAS", "")).strip(), 0)
                if m_num > 0:
                    try:
                        oni_obs_map[(int(r["YR"]), m_num)] = float(r["ANOM"])
                    except (ValueError, TypeError):
                        pass

    # Recent context (last 4 months before the forecast origin) for projections
    recent_context = []
    context_tail = context_history[-4:]
    for idx, h in enumerate(context_tail):
        parts = h["date"].split("-")
        label = f"{parts[1]}/{parts[0][2:]}"
        recent_context.append({
            "date": label,
            "actual": h["oni"],
            "prediction": h["oni"] if idx == len(context_tail) - 1 else None,
            "isPrediction": False,
        })

    latest_dt = origin_dt

    def forecast_from_latest(horizon: int) -> float | None:
        try:
            value = latest_forecast(horizon, root, origin=origin_point["date"])
        except Exception as exc:  # noqa: BLE001 - keep the exporter usable with partial artifacts
            sys.stderr.write(f"warning: latest {horizon}m forecast unavailable ({exc})\n")
            return None
        return float(value) if value is not None else None

    pred_h1 = forecast_from_latest(1)
    pred_h3 = forecast_from_latest(3)
    pred_h6 = forecast_from_latest(6)
    pred_h9 = forecast_from_latest(9)
    pred_h12 = forecast_from_latest(12)

    forecast_targets: dict[int, list[dict[str, Any]]] = {}
    for h in horizons:
        targets_for_h = []
        for i in range(1, h + 1):
            target_dt = latest_dt + pd.DateOffset(months=i)
            label = f"{target_dt.month:02d}/{str(target_dt.year)[2:]}"
            actual_val = oni_obs_map.get((target_dt.year, target_dt.month))
            if actual_val is not None:
                actual_val = round(actual_val, 2)

            if i == 1 and pred_h1 is not None:
                val = pred_h1
            elif i == 3 and pred_h3 is not None:
                val = pred_h3
            elif i == 6 and pred_h6 is not None:
                val = pred_h6
            elif i == 9 and pred_h9 is not None:
                val = pred_h9
            elif i == 12 and pred_h12 is not None:
                val = pred_h12
            elif i == 2:
                if pred_h1 is not None and pred_h3 is not None:
                    val = (pred_h1 + pred_h3) / 2.0
                else:
                    val = pred_h3 if pred_h3 is not None else pred_h1
            elif i in (4, 5):
                if pred_h3 is not None and pred_h6 is not None:
                    frac = (i - 3) / 3.0
                    val = pred_h3 + frac * (pred_h6 - pred_h3)
                else:
                    val = pred_h6 if pred_h6 is not None else pred_h3
            elif i in (7, 8):
                if pred_h6 is not None and pred_h9 is not None:
                    frac = (i - 6) / 3.0
                    val = pred_h6 + frac * (pred_h9 - pred_h6)
                else:
                    val = pred_h9 if pred_h9 is not None else pred_h6
            elif i in (10, 11):
                if pred_h9 is not None and pred_h12 is not None:
                    frac = (i - 9) / 3.0
                    val = pred_h9 + frac * (pred_h12 - pred_h9)
                else:
                    val = pred_h12 if pred_h12 is not None else pred_h9
            else:
                val = None

            # Classify the phase from the value that is actually displayed, so
            # the label can never contradict the shown number. display_value()
            # keeps boundary-adjacent predictions off the +/-0.5 line, which is
            # what makes this page agree with the classification table.
            shown_val = None if val is None else display_value(val)

            targets_for_h.append({
                "date": label,
                "actual": actual_val,
                "prediction": shown_val,
                "phase": phase(shown_val) if shown_val is not None else None,
                "isPrediction": True,
            })
        forecast_targets[h] = targets_for_h

    forecast_series = {
        h: [dict(item) for item in recent_context] + forecast_targets.get(h, [])
        for h in horizons
    }

    evaluation: dict[str | int, Any] = {}
    for h in horizons:
        sh = str(h)
        if sh not in metrics:
            continue
        matrix = metrics[sh]["test"]["confusion_matrix"]
        total_correct = sum(matrix[i][i] for i in range(len(matrix)))
        total_samples = sum(sum(row) for row in matrix)
        test_acc = round(metrics[sh]["test"]["accuracy"] * 100, 1)
        val_acc = round(metrics[sh]["validation"]["accuracy"] * 100, 1)

        if h == 1:
            verdict = "Andal"
            tone = "good"
            matrix_note = f"{total_correct} benar dari {total_samples}. Prediksi stabil pada variasi fase."
        elif h == 3:
            verdict = "Trivial majority class"
            tone = "warn"
            matrix_note = f"Akurasi {test_acc}% semu — model memprediksi seluruh sampel uji sebagai Netral."
        elif h == 6:
            verdict = "Gagal"
            tone = "bad"
            matrix_note = f"{total_correct} benar dari {total_samples}. Kinerja rendah akibat barrier musim semi ENSO."
        elif h == 9:
            verdict = "Tidak Andal"
            tone = "bad"
            matrix_note = f"{total_correct} benar dari {total_samples}. Kinerja rendah akibat akumulasi galat multi-step."
        else:
            verdict = "Eksperimental / Noise"
            tone = "bad"
            matrix_note = f"{total_correct} benar dari {total_samples}. Batas prediktabilitas model empiris terlampaui."

        val_bal = (
            round(metrics[sh]["validation"]["balanced_accuracy"] * 100, 1)
            if "balanced_accuracy" in metrics[sh]["validation"]
            else None
        )
        test_bal = (
            round(metrics[sh]["test"]["balanced_accuracy"] * 100, 1)
            if "balanced_accuracy" in metrics[sh]["test"]
            else None
        )
        val_f1 = (
            round(metrics[sh]["validation"]["macro_f1"] * 100, 1)
            if "macro_f1" in metrics[sh]["validation"]
            else None
        )
        test_f1 = (
            round(metrics[sh]["test"]["macro_f1"] * 100, 1)
            if "macro_f1" in metrics[sh]["test"]
            else None
        )

        evaluation[h] = {
            "label": f"{h} bulan",
            "verdict": verdict,
            "tone": tone,
            "accuracy": {
                "val": val_acc,
                "test": test_acc,
            },
            "balanced": {"val": val_bal, "test": test_bal} if val_bal is not None else None,
            "f1": {"val": val_f1, "test": test_f1} if val_f1 is not None else None,
            "rmse": {
                "val": round(metrics[sh]["validation"]["lstm_oni_rmse"], 3),
                "test": round(metrics[sh]["test"]["lstm_oni_rmse"], 3),
            },
            "maeModel": derived[sh]["kmrvMae"] if sh in derived else None,
            "maeBaseline": derived[sh]["persistenceMae"] if sh in derived else None,
            "matrix": matrix,
            "matrixNote": matrix_note,
        }

    latest_snapshot = {
        "period": latest["date"],
        "date": latest["date"],
        "oni": latest["oni"],
        "oni_anom": latest["oni"],
        "soi": latest["soi"],
        "dmi": latest["dmi"],
        "phase": phase(latest["oni"]),
        "phaseRule": "El Nino >= +0.5; La Nina <= -0.5; Netral (-0.5, +0.5)",
    }

    data = {
        "meta": {
            "datasetStart": history[0]["date"],
            "datasetEnd": latest["date"],
            "rows": len(history),
            "source": "dataset/features_master_unscaled.csv",
            "actualsSource": "dataset/data_oni/oni.csv (NOAA CPC ONI; season centered on middle month)",
            "modelSource": "model/enso_ensemble_*m/lstm_horizon_*m.pt",
            "bestValidationHorizon": manifest.get("best_validation_horizon_months"),
            "phaseRule": "El Nino >= +0,5 C; La Nina <= -0,5 C; Netral (-0,5, +0,5)",
            "climatology": (
                "Anomali SST = SST - rata-rata bulan yang sama "
                f"({int(history[0]['date'][:4])}-{int(latest['date'][:4]) - 1})"
            ),
            "forecastOrigin": origin_point["date"],
            "forecastOriginOni": origin_point["oni"],
            "forecastOriginPhase": phase(origin_point["oni"]),
            "forecastNativeHorizons": sorted(horizons),
            "forecastInterpolation": "Bulan di antara horizon native diinterpolasi linear",
            "persistenceBaseline": "ONI pada bulan forecast origin",
        },
        "latestSnapshot": latest_snapshot,
        "latest": {
            **latest,
            "phase": phase(latest["oni"]),
            "previousDate": previous["date"],
            "deltaOni": round(latest["oni"] - previous["oni"], 3),
        },
        "domainAnomalies": domain_anomalies,
        "history": history,
        "regions": regions,
        "facts": {
            "counts": counts,
            "warmestOni": {"value": warmest["oni"], "date": warmest["date"]},
            "coldestOni": {"value": coldest["oni"], "date": coldest["date"]},
            "warmestRegion": {
                "name": warmest_region["name"],
                "anomaly": warmest_region["anomaly"],
            },
        },
        "metrics": metrics,
        "derived": derived,
        "testPredictions": test_predictions,
        "heatmap": heatmap,
        "annualPhases": annual_phases,
        "forecastSeries": forecast_series,
        "evaluation": evaluation,
    }

    return data


def write_js_module(data: dict[str, Any], out_path: Path) -> None:
    text = (
        "// Generated from dataset/features_master_unscaled.csv, "
        "dataset/data_oni/oni.csv, and model/ artifacts. Do not hand-edit.\n"
    )
    text += "export const realData = " + json.dumps(data, indent=2) + ";\n\n"
    text += "export const latestSnapshot = realData.latestSnapshot;\n"
    text += "export const domainAnomalies = realData.domainAnomalies;\n"
    text += "export const history = realData.history;\n"
    text += "export const evaluation = realData.evaluation;\n\n"
    text += "export const meta = realData.meta;\n"
    text += "export const latest = realData.latest;\n"
    text += "export const regions = realData.regions;\n"
    text += "export const facts = realData.facts;\n"
    text += "export const metrics = realData.metrics;\n"
    text += "export const derived = realData.derived;\n"
    text += "export const testPredictions = realData.testPredictions;\n"
    text += "export const heatmap = realData.heatmap;\n"
    text += "export const annualPhases = realData.annualPhases;\n"
    text += "export const forecastSeries = realData.forecastSeries;\n"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export dashboard data from CSV and artifacts.")
    parser.add_argument(
        "--horizons",
        nargs="+",
        type=int,
        default=[1, 3, 6, 9, 12],
        help="List of forecast horizons in months (e.g. 1 3 6 9 12)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUT,
        help="Output JS file path",
    )
    parser.add_argument(
        "--origin",
        default=DEFAULT_FORECAST_ORIGIN,
        help=(
            "Forecast origin YYYY-MM (default: 2026-01). Pass 'latest' to anchor "
            "on the latest feature month."
        ),
    )
    args = parser.parse_args()

    data = generate_data(args.horizons, forecast_origin=args.origin)
    write_js_module(data, args.out)

    history = data["history"]
    latest = data["latest"]
    print(f"wrote {args.out} ({len(history)} rows)")
    print(f"forecast origin {data['meta']['forecastOrigin']}")
    print(
        f"latest {latest['date']} ONI {latest['oni']} phase {latest['phase']} "
        f"SST Nino34 {latest['sst']['nino34']} anomaly {latest['sstAnom']['nino34']}"
    )


if __name__ == "__main__":
    main()
