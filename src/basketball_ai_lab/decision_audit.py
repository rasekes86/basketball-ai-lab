"""Auditoría V4 *shadow*: decisiones reproducibles sin alterar el 3+1.

Solo los picks congelados y liquidados se usan como etiquetas. Una probabilidad
alternativa solo se puntúa si su histórico ya estaba liquidado al archivarla.
Nunca sustituye probabilidades operativas, cuotas ni resultados.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from math import log
from pathlib import Path

VERSION = "nba-decision-audit-v4.0"
MIN_TRAIN = 30
SHRINK = 40.0


def _time(value):
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (TypeError, ValueError):
        return None


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if value == value and abs(value) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _score(probability, outcome):
    probability = max(.001, min(.999, probability))
    return ((probability - outcome) ** 2, -log(probability if outcome else 1 - probability))


def _summary(rows):
    if not rows:
        return {"n": 0, "games": 0, "hit_rate_pct": None, "mean_p_pct": None,
                "brier": None, "logloss": None, "calibration_gap_pp": None}
    n = len(rows)
    observed = sum(row["y"] for row in rows) / n
    predicted = sum(row["p"] for row in rows) / n
    scores = [_score(row["p"], row["y"]) for row in rows]
    return {"n": n, "games": len({row["event_id"] for row in rows}),
            "hit_rate_pct": round(100 * observed, 2),
            "mean_p_pct": round(100 * predicted, 2),
            "brier": round(sum(s[0] for s in scores) / n, 6),
            "logloss": round(sum(s[1] for s in scores) / n, 6),
            "calibration_gap_pp": round(100 * (observed - predicted), 2)}


def _valid_pick(record):
    if not isinstance(record, dict):
        return None
    if record.get("status") not in ("ACIERTO", "FALLO"):
        return None
    y = 1 if record["status"] == "ACIERTO" else 0
    if record.get("result") != y:
        return None
    p = _number(record.get("probability"))
    created = _time(record.get("created_utc"))
    start = _time(record.get("start_utc"))
    settled = _time(record.get("settled_utc"))
    event = str(record.get("event_id") or "")
    market = str(record.get("market") or "")
    if (p is None or not 0 < p < 1 or not created or not start or not settled
            or not created < start <= settled or not event or not market
            or record.get("retrospective") is True):
        return None
    return {"event_id": event, "market": market,
            "version": str(record.get("model_version") or "SIN_VERSION"),
            "p": p, "y": y, "created": created, "settled": settled,
            "start": start}


def _calibration_bins(rows):
    result = []
    for low in (0, .2, .4, .6, .8):
        sample = [r for r in rows if low <= r["p"] < low + .2 or
                  (low == .8 and r["p"] == 1)]
        if sample:
            result.append({"band": f"{int(low * 100)}-{int((low + .2) * 100)}",
                           **_summary(sample)})
    return result


def _walkforward(rows):
    """Entrena el residual solo con registros realmente liquidados antes de T.

    No emplea el resultado del mismo evento, aunque hubiera un error de fechas.
    La corrección es exploratoria; umbral fijo sin optimizar sobre el holdout.
    """
    evaluated = []
    for row in sorted(rows, key=lambda x: (x["created"], x["event_id"], x["market"])):
        prior = [p for p in rows
                 if p["market"] == row["market"] and p["version"] == row["version"]
                 and p["event_id"] != row["event_id"] and p["settled"] <= row["created"]]
        unique = len({r["event_id"] for r in prior})
        if len(prior) < MIN_TRAIN or unique < MIN_TRAIN:
            continue
        error = sum(p["y"] - p["p"] for p in prior) / len(prior)
        corrected = max(.01, min(.99, row["p"] + error * len(prior) / (len(prior) + SHRINK)))
        evaluated.append({**row, "shadow_p": corrected, "train_rows": len(prior)})
    if not evaluated:
        return {"status": "SIN_HOLDOUT_ELEGIBLE", "n": 0,
                "promote": False, "explanation": "No hay suficiente historial anterior liquidado."}
    base = [_score(x["p"], x["y"]) for x in evaluated]
    alt = [_score(x["shadow_p"], x["y"]) for x in evaluated]
    n = len(evaluated)
    base_brier, base_loss = (sum(x[i] for x in base) / n for i in (0, 1))
    alt_brier, alt_loss = (sum(x[i] for x in alt) / n for i in (0, 1))
    return {"status": "SOLO_SHADOW", "n": n,
            "games": len({x["event_id"] for x in evaluated}),
            "baseline_brier": round(base_brier, 6),
            "shadow_brier": round(alt_brier, 6),
            "baseline_logloss": round(base_loss, 6),
            "shadow_logloss": round(alt_loss, 6),
            "delta_brier_base_minus_shadow": round(base_brier - alt_brier, 6),
            "delta_logloss_base_minus_shadow": round(base_loss - alt_loss, 6),
            "promote": False,
            "explanation": "No cambia producción sin holdout futuro independiente y precios reales."}


def _priced_extras(extras):
    grouped = defaultdict(list)
    exclusions = defaultdict(int)
    for row in extras.values():
        if not isinstance(row, dict):
            exclusions["formato_invalido"] += 1
            continue
        if row.get("status") not in ("ACIERTO", "FALLO"):
            exclusions["pendiente_o_anulada"] += 1
            continue
        created, captured = _time(row.get("created_utc")), _time(row.get("captured_utc"))
        start, updated = _time(row.get("start_utc")), _time(row.get("quote_updated_utc"))
        price, p = _number(row.get("real_price")), _number(row.get("probability"))
        if (row.get("real_price_status") != "OFRECIDA_API_REGISTRADA" or
                not created or not captured or not start or not updated or
                not updated <= captured <= start or not created < start or
                price is None or not 1 < price <= 100 or
                p is None or not 0 < p < 1):
            exclusions["cuota_no_verificable_prepartido"] += 1
            continue
        if row.get("result") != (1 if row["status"] == "ACIERTO" else 0):
            exclusions["resultado_incoherente"] += 1
            continue
        grouped[str(row.get("market") or "SIN_MERCADO")].append({
            "result": row["result"], "price": price, "p": p,
            "event": row.get("event_id")})
    by_market = {}
    for market, values in sorted(grouped.items()):
        n = len(values)
        profit = sum(v["price"] - 1 if v["result"] else -1 for v in values)
        by_market[market] = {
            "n": n, "games": len({v["event"] for v in values}),
            "wins": sum(v["result"] for v in values),
            "profit_units_simulated": round(profit, 3),
            "roi_pct_simulated": round(100 * profit / n, 2),
            "mean_model_ev_pct": round(100 * sum(v["p"] * v["price"] - 1 for v in values) / n, 2),
            "basis": "PRECIO_REAL_ARCHIVADO; NO APUESTA REAL"
        }
    return {"by_market": by_market, "excluded": dict(exclusions),
            "total_priced_settled": sum(x["n"] for x in by_market.values())}


def build_report(picks, extras):
    """Solo lectura; no consume APIs ni edita los archivos de origen."""
    good = [_valid_pick(p) for p in picks.values()]
    rows = [r for r in good if r is not None]
    by_market = defaultdict(list)
    by_version = defaultdict(list)
    for row in rows:
        by_market[row["market"]].append(row)
        by_version[row["version"]].append(row)
    report = {
        "version": VERSION,
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "archive_originals_unchanged": True, "auto_promote": False,
        "top3": {"archived": len(picks), "valid_settled": len(rows),
                 "excluded_or_pending": len(picks) - len(rows),
                 "overall": _summary(rows),
                 "by_market": {k: {"metrics": _summary(v),
                                  "bins": _calibration_bins(v)}
                               for k, v in sorted(by_market.items())},
                 "by_version": {k: _summary(v) for k, v in sorted(by_version.items())},
                 "shadow_calibration": _walkforward(rows)},
        "real_price_additional": _priced_extras(extras),
        "decisions": {
            "automatic_retraining": "BLOCKED_PENDING_INDEPENDENT_FORWARD_TEST",
            "mandatory_three": False,
            "extra_without_verified_price": "ABSTAIN",
            "note": "La tasa de acierto y las cuotas justas no acreditan rentabilidad."
        }
    }
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Diagnóstico prequential NBA sin modificar pronósticos")
    parser.add_argument("--picks", default="data/picks.json")
    parser.add_argument("--extras", default="data/extras.json")
    parser.add_argument("--output", default="research/decision_audit.json")
    args = parser.parse_args(argv)
    picks = json.loads(Path(args.picks).read_text(encoding="utf-8"))
    extras = json.loads(Path(args.extras).read_text(encoding="utf-8"))
    if not isinstance(picks, dict) or not isinstance(extras, dict):
        parser.error("Se esperan archivos JSON con diccionarios")
    report = build_report(picks, extras)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("NBA V4 shadow:", report["top3"]["valid_settled"], "liquidadas;",
          report["real_price_additional"]["total_priced_settled"], "con cuota real.")


if __name__ == "__main__":
    main()
