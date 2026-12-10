from backend.services.v2_week_reprogramming_service import build_view

def test_adjustment_preserves_original_and_prevents_duplicates():
    original = [{"programacion_item_id": 1, "numero_ot": "OT-1", "finalizado": False},
                {"programacion_item_id": 2, "numero_ot": "OT-2", "finalizado": True}]
    outside = [{"numero_ot": "OT-3"}, {"numero_ot": "OT-2"}]
    tracking = {"rows": original, "programming": {}}
    first = build_view(tracking, outside, [])
    assert [r["numero_ot"] for r in first["retiros"]] == ["OT-1"]
    assert [r["numero_ot"] for r in first["incorporaciones"]] == ["OT-3"]
    change = {"id": 1, "item_retirado_id": 1, "ot_retirada": "OT-1",
              "ot_incorporada": "OT-3", "incorporada": outside[0]}
    result = build_view(tracking, outside, [change])
    assert result["original_resumen"]["cumplimiento_ot"] == 50
    assert result["ajustada_resumen"]["cumplimiento_ot"] == 100
    assert not result["retiros"] and not result["incorporaciones"]
    assert original[0]["numero_ot"] == "OT-1"
    original[0]["finalizado"] = True
    conflict = build_view(tracking, outside, [change])
    assert conflict["conflictos"] == [1]
    assert conflict["ajustada"][0]["numero_ot"] == "OT-1"

def test_unknown_and_manual_discrepancy_are_not_eligible():
    rows = [{"programacion_item_id": 1, "numero_ot": "OT-1", "finalizado": None},
            {"programacion_item_id": 2, "numero_ot": "OT-2", "finalizado": False, "estado_automatico": "FINALIZADA"}]
    assert not build_view({"rows": rows, "programming": {}}, [], [])["retiros"]

def test_return_to_origin_and_restore():
    rows = [{"programacion_item_id": i, "numero_ot": f"OT-{i}", "finalizado": False,
             "requiere_parada": i == 2, "origen_backlog": i == 3} for i in range(1,4)]
    outside = [{"numero_ot": f"EXT-{i}"} for i in range(1,4)]
    changes = [{"id": i, "item_retirado_id": i, "ot_retirada": f"OT-{i}",
                "ot_incorporada": f"EXT-{i}", "incorporada": outside[i-1]} for i in range(1,4)]
    tracking = {"rows": rows, "programming": {"estado": "GUARDADA"}}
    view = build_view(tracking, outside, changes)
    assert [view["retornadas"][k][0]["numero_ot"] for k in ("operating","stopped","backlog")] == ["OT-1","OT-2","OT-3"]
    restored = build_view(tracking, outside, changes + [{**changes[0], "id": 4, "reversion_de": 1}])
    assert not restored["retornadas"]["operating"]
    assert restored["ajustada"][0]["numero_ot"] == "OT-1"
    assert restored["incorporaciones"][0]["numero_ot"] == "EXT-1"
    assert restored["revertidos"] == [1]
    assert len(restored["cambios"]) == 4
    closed = build_view({**tracking,"programming":{"estado":"CERRADA"}}, outside, changes)
    assert not any(closed["retornadas"].values())


def test_batch_comments_and_duplicate_validation():
    import pytest
    from backend.services.v2_week_reprogramming_service import prepare_batch
    from backend.services.v2_week_tracking_service import V2WeeklyTrackingError
    view = {"retiros":[{"programacion_item_id":1,"numero_ot":"A"},{"programacion_item_id":2,"numero_ot":"B"}],
            "incorporaciones":[{"numero_ot":"C"},{"numero_ot":"D"}]}
    pairs = [{"item_id":1,"numero_ot":"C","comentario_retiro":"Repuesto"},
             {"item_id":2,"numero_ot":"D","comentario_incorporacion":"Prioridad"}]
    result = prepare_batch(view,pairs,"Producción")
    assert len(result)==2 and "General: Producción" in result[0][2]
    assert result[0][0]["comentario_retiro"]=="Repuesto"
    assert result[1][1]["comentario_incorporacion"]=="Prioridad"
    with pytest.raises(V2WeeklyTrackingError):
        prepare_batch(view,[pairs[0],pairs[0]],"General")
    with pytest.raises(V2WeeklyTrackingError):
        prepare_batch(view,[{"item_id":1,"numero_ot":"C"}],"")
