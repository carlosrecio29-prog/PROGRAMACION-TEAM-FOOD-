"""El cierre mensual usa cartera vigente de Google sin cambiar programación histórica."""
from datetime import date
from pathlib import Path

from backend.services.v2_progress_service import _current_portfolio_total


def test_mecanica_noviembre_2026_preserves_completed_and_withdraws_22_pending():
    assert _current_portfolio_total(
        original=187, finalized=139, withdrawn=22,
        has_verified_source=True, month=date(2026,11,1),
        officially_closed=False
    ) == 165


def test_finalized_ot_never_disappear_from_monthly_denominator():
    assert _current_portfolio_total(
        original=40, finalized=37, withdrawn=10,
        has_verified_source=True, month=date(2026,11,1),
        officially_closed=False
    ) == 37


def test_legacy_or_closed_month_does_not_change():
    for month,closed,has_source in [
        (date(2026,10,1),False,True),
        (date(2026,11,1),True,True),
        (date(2026,11,1),False,False),
    ]:
        assert _current_portfolio_total(
            original=187,finalized=139,withdrawn=22,
            has_verified_source=has_source,month=month,officially_closed=closed
        ) == 187


def test_source_membership_not_mutating_weekly_programming():
    root=Path(__file__).resolve().parents[1]
    code=(root/"backend/services/v2_progress_service.py").read_text(encoding="utf-8")
    cte=code[code.index("no_longer_in_month AS ("):code.index("base_summary AS (")]
    assert "gs.ultima_sincronizacion_id IS DISTINCT FROM sr.id" in cte
    assert "gs.estado='PENDIENTE'" in cte
    assert "AND c.orden_mantenimiento_id IS NULL" in cte
    assert "base_universe b" in cte
    assert "UPDATE programacion.programacion_item_v2" not in cte
    assert "UPDATE programacion.programacion_semanal_v2" not in cte
    assert "total_ot_original" in code and "total_ot_vigente" in code


def test_formal_close_freezes_monthly_specialty_snapshot():
    root=Path(__file__).resolve().parents[1]
    close=(root/"backend/services/v2_monthly_close_service.py").read_text(encoding="utf-8")
    report=(root/"backend/services/v2_progress_service.py").read_text(encoding="utf-8")
    assert '"monthly_progress_by_specialty": progress.get("monthly_progress_by_specialty") or []' in close
    assert "frozen_specialties" in report
    assert "frozen_by_spec.get(x[" in report


def test_close_month_button_syncs_and_polls_before_reloading_progress():
    root=Path(__file__).resolve().parents[1]
    ui=(root/"frontend/src/components/MonthlyClose.jsx").read_text(encoding="utf-8")
    app=(root/"frontend/src/App.jsx").read_text(encoding="utf-8")
    assert "syncGoogleSheetNow(year, month)" in ui
    assert "getSheetSyncStatus(year, month)" in ui
    assert 'request.estado === "COMPLETADA"' in ui
    assert "await load();" in ui
    assert "Actualizar base y cartera vigente" in ui
    assert 'accessRole !== "admin"' in ui
    assert "Cartera original:" in ui and "Cartera vigente:" in ui
    assert "<MonthlyClose year={year} month={month} accessRole={accessRole} />" in app


def test_past_month_sync_allowed_before_monthly_close_even_if_weeks_closed():
    root=Path(__file__).resolve().parents[1]
    source=(root/"backend/services/v2_sheet_sync_service.py").read_text(encoding="utf-8")
    candidate=source[source.index("def _past_period_still_open("):source.index("def _validate_active_period(")]
    assert "ps.estado IN ('GUARDADA','CERRADA')" in candidate
    assert "cm.estado <> 'ABIERTO'" in candidate
    snapshots=source[source.index("def _week_snapshots("):source.index("def sync_month(")]
    assert "AND estado = 'GUARDADA'" in snapshots
