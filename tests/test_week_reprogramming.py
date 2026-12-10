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
