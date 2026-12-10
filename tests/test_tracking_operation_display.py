from backend.services import v2_manual_tracking_service as tracking

def test_active_operation_exclusion_preserves_closed_rows(monkeypatch):
    class Result:
        def __init__(self, rows): self.rows = rows
        def mappings(self): return self.rows
        def scalars(self): return self.rows
    class Conn:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def execute(self, query, params):
            return Result([1] if "gs.es_operacion=true" in str(query) else [])
    class Engine:
        def connect(self): return Conn()
    monkeypatch.setattr(tracking, "get_engine", lambda: Engine())
    for state, expected in [("GUARDADA", 1), ("CERRADA", 2)]:
        monkeypatch.setattr(tracking, "_get", lambda _: {
            "programming": {"estado": state},
            "rows": [
                {"programacion_item_id": 1, "numero_ot": "OT-16378-26", "hh_programadas": 2, "finalizado": None},
                {"programacion_item_id": 2, "hh_programadas": 3, "finalizado": False},
            ],
            "latest": {},
        } | {"latest": {"id": 1}})
        result = tracking.get_week_tracking(10)
        assert len(result["rows"]) == expected
        assert result["latest"]["total_items"] == expected
        assert result["latest"]["hh_programadas"] == (3 if expected == 1 else 5)
        assert result["latest"]["sin_coincidencia"] == expected - 1

        assert result.get("excluidas_por_operacion", []) == ([{"programacion_item_id": 1, "numero_ot": "OT-16378-26"}] if state == "GUARDADA" else [])
