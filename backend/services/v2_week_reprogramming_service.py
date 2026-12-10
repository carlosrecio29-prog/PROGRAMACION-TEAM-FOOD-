from __future__ import annotations

import json
from typing import Any
from sqlalchemy import text
from backend.database import get_engine
from backend.services.v2_manual_tracking_service import get_week_tracking
from backend.services.v2_week_tracking_service import V2WeeklyTrackingError
from backend.services.v2_sheet_sync_service import weekly_finalized_outside_programming
from backend.services.v2_reprogramming_hours import enrich_hours, enrich_events


def _key(value: Any) -> str:
    return str(value or "").strip().upper()


def _pending(row):
    return (row.get("finalizado") is False and not row.get("anulado")
            and row.get("estado_automatico") != "FINALIZADA"
            and bool(_key(row.get("numero_ot"))))


def build_view(tracking, outside, changes):
    original = tracking.get("rows") or []
    original_keys = {_key(row.get("numero_ot")) for row in original}
    reversed_ids = {c["reversion_de"] for c in changes if c.get("reversion_de") is not None}
    active = [c for c in changes if c.get("reversion_de") is None and c["id"] not in reversed_ids]
    used_out = {c["ot_retirada"] for c in active}
    used_in = {c["ot_incorporada"] for c in active}
    pending = [r for r in original if _pending(r)
               and _key(r["numero_ot"]) not in used_out
               and sum(_key(x.get("numero_ot")) == _key(r["numero_ot"]) for x in original) == 1]
    candidates = {}
    for row in outside:
        key = _key(row.get("numero_ot"))
        if key and key not in original_keys and key not in used_in:
            candidates[key] = {**row, "numero_ot": key}
    adjusted = [{**r, "ajuste": "ORIGINAL"} for r in original]
    conflicts = []
    returned = {"operating": [], "stopped": [], "backlog": []}
    for c in active:
        matches = [r for r in adjusted if r.get("programacion_item_id") == c["item_retirado_id"]
                   and _key(r.get("numero_ot")) == c["ot_retirada"]]
        if (len(matches) != 1 or not _pending(matches[0])
                or c["ot_incorporada"] in original_keys):
            conflicts.append(c["id"])
            continue
        idx = adjusted.index(matches[0])
        outgoing = matches[0]
        if tracking["programming"].get("estado") != "CERRADA":
            group = ("backlog" if outgoing.get("origen") == "BACKLOG" or outgoing.get("origen_backlog")
                     else "stopped" if outgoing.get("requiere_parada") else "operating")
            returned[group].append({**outgoing, "cambio_id": c["id"],
                                    "motivo_retiro": c.get("motivo"), "ot_sustituta": c["ot_incorporada"]})
        incoming = c["incorporada"]
        adjusted[idx] = {**incoming, "ajuste": "INCORPORADA FUERA DE PROGRAMACIÓN",
                         "programacion_item_id": None, "finalizado": True,
                         "hh_programadas": incoming.get("hh_estimada"),
                         "estado_calendario": "FINALIZADA"}
    def counts(rows):
        valid = [r for r in rows if not r.get("anulado")]
        done = sum(r.get("finalizado") is True for r in valid)
        return {"total": len(rows), "finalizadas": done,
                "cumplimiento_ot": round(100 * done / len(valid), 1) if valid else None}
    return {"original": original, "ajustada": adjusted, "retiros": pending,
            "incorporaciones": list(candidates.values()), "cambios": changes,
            "conflictos": conflicts, "retornadas": returned, "revertidos": sorted(reversed_ids),
            "activos": [c["id"] for c in active], "original_resumen": counts(original),
            "ajustada_resumen": counts(adjusted), "programming": tracking["programming"]}


def _load(conn, programming_id):
    tracking = get_week_tracking(programming_id)
    p = tracking["programming"]
    week = p["semana_inicio"]
    legacy = tracking.get("unplanned", {}).get("rows", [])
    if (week.year, week.month) >= (2026, 11):
        rows = weekly_finalized_outside_programming(
            year=week.year, month=week.month, specialty=p["especialidad"],
            week_start=week, week_end=p["semana_fin"])["rows"]
        hh_by_ot = {_key(r.get("numero_ot")): r.get("hh_estimada") for r in legacy
                    if r.get("hh_estimada") is not None}
        outside = enrich_hours(conn,[{**r, "hh_estimada": None} for r in rows],p["especialidad"])
        outside = [{**r, "hh_estimada": hh_by_ot.get(_key(r.get("numero_ot"))) if r.get("hh_estimada") is None and (hh_by_ot.get(_key(r.get("numero_ot"))) or 0)>0 else r.get("hh_estimada")} for r in outside]
    else:
        outside = [r for r in legacy if _key(r.get("estado_calendario")) in {"FINALIZADA", "FINALIZADO"}]
    changes = [dict(r) for r in conn.execute(text("""
        SELECT -id AS id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,
               motivo,actor,registrado_en,NULL::bigint AS reversion_de
        FROM programacion.reprogramacion_semanal_auditoria_v2
        WHERE programacion_id=:id
        UNION ALL
        SELECT id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,
               motivo,actor,registrado_en,reversion_de
        FROM programacion.reprogramacion_semanal_evento_v2
        WHERE programacion_id=:id
        ORDER BY registrado_en,id
    """), {"id": programming_id}).mappings()]
    changes = enrich_events(conn,changes,p["especialidad"])
    return build_view(tracking, outside, changes)


def get_reprogramming(programming_id):
    with get_engine().connect() as conn:
        return _load(conn, programming_id)


def prepare_batch(view, pairs, general=""):
    general = str(general or "").strip()
    if not 1 <= len(pairs) <= 200:
        raise V2WeeklyTrackingError("Selecciona entre 1 y 200 sustituciones.")
    outs = {r["programacion_item_id"]: r for r in view["retiros"]}
    ins = {_key(r["numero_ot"]): r for r in view["incorporaciones"]}
    seen_out, seen_in = set(), set()
    result = []
    for pair in pairs:
        item_id, key = pair["item_id"], _key(pair["numero_ot"])
        if item_id in seen_out or key in seen_in or item_id not in outs or key not in ins:
            raise V2WeeklyTrackingError("Una selección no es válida, se repite o ya fue utilizada. Actualiza la semana.")
        out_comment = str(pair.get("comentario_retiro") or "").strip()
        in_comment = str(pair.get("comentario_incorporacion") or "").strip()
        single = str(pair.get("motivo") or "").strip()
        reason = " | ".join(label + value for label, value in [
            ("General: ", general), ("Retiro: ", out_comment),
            ("Incorporación: ", in_comment), ("", single)] if value)
        if not reason or len(reason) > 1000:
            raise V2WeeklyTrackingError("Cada sustitución requiere comentario general o individual (máximo 1000 caracteres en conjunto).")
        seen_out.add(item_id)
        seen_in.add(key)
        outgoing = {**outs[item_id], "comentario_retiro": out_comment, "comentario_general": general}
        incoming = {**ins[key], "comentario_incorporacion": in_comment, "comentario_general": general}
        result.append((outgoing, incoming, reason))
    return result


def save_reprogramming_batch(programming_id, pairs, general, actor):
    with get_engine().begin() as conn:
        state = conn.execute(text("""
            SELECT estado FROM programacion.programacion_semanal_v2
            WHERE id=:id FOR UPDATE
        """), {"id": programming_id}).scalar()
        if state is None or state == "CERRADA":
            raise V2WeeklyTrackingError("La programación no existe o ya está cerrada.")
        prepared = prepare_batch(_load(conn, programming_id), pairs, general)
        conn.execute(text("""
            INSERT INTO programacion.reprogramacion_semanal_evento_v2
            (programacion_id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,motivo,actor)
            VALUES (:id,:item,:out,:in,CAST(:retirada AS jsonb),CAST(:incorporada AS jsonb),:motivo,:actor)
        """), [{"id": programming_id, "item": outgoing["programacion_item_id"],
               "out": _key(outgoing["numero_ot"]), "in": incoming["numero_ot"],
               "retirada": json.dumps(outgoing, default=str), "incorporada": json.dumps(incoming, default=str),
               "motivo": reason, "actor": actor} for outgoing, incoming, reason in prepared])
    return get_reprogramming(programming_id)


def save_reprogramming(programming_id, item_id, numero_ot, motivo, actor):
    return save_reprogramming_batch(programming_id, [{"item_id": item_id, "numero_ot": numero_ot, "motivo": motivo}], "", actor)

def restore_reprogramming(programming_id, change_id, motivo, actor):
    motivo = str(motivo or "").strip()
    if not motivo or len(motivo) > 1000:
        raise V2WeeklyTrackingError("Indica el motivo de reincorporación.")
    with get_engine().begin() as conn:
        state = conn.execute(text("""
            SELECT estado FROM programacion.programacion_semanal_v2
            WHERE id=:id FOR UPDATE
        """), {"id": programming_id}).scalar()
        if state is None or state == "CERRADA":
            raise V2WeeklyTrackingError("La programación no existe o ya está cerrada.")
        view = _load(conn, programming_id)
        change = next((c for c in view["cambios"] if c["id"] == change_id and change_id in view["activos"]), None)
        if not change:
            raise V2WeeklyTrackingError("La sustitución ya no está activa. Actualiza la semana.")
        conn.execute(text("""
            INSERT INTO programacion.reprogramacion_semanal_evento_v2
            (programacion_id,item_retirado_id,ot_retirada,ot_incorporada,retirada,incorporada,motivo,actor,reversion_de)
            VALUES (:id,:item,:out,:in,CAST(:retirada AS jsonb),CAST(:incorporada AS jsonb),:motivo,:actor,:ref)
        """), {"id": programming_id, "item": change["item_retirado_id"], "out": change["ot_retirada"],
               "in": change["ot_incorporada"], "retirada": json.dumps(change["retirada"], default=str),
               "incorporada": json.dumps(change["incorporada"], default=str),
               "motivo": motivo, "actor": actor, "ref": change_id})
    return get_reprogramming(programming_id)
