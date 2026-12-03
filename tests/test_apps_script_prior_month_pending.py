"""Guard against stale Apps Script dropping prior-month requests.

The App Script project is private and updated manually from the matching
Code.gs version in the repository, not by a Vercel production deployment.
"""
from pathlib import Path


def test_apps_script_processes_signed_pending_november_in_december():
    root = Path(__file__).resolve().parents[1]
    source = (root / "scripts/google_apps_script/Code.gs").read_text(encoding="utf-8")
    start = source.index("function cekAtenderSolicitudes()")
    end = source.index("function cekSincronizacionDiaria()", start)
    routine = source[start:end]

    assert "cekApi_('/api/v2/sheet-sync/pending', 'get')" in routine
    assert "cekEnviarMes_(item.year, item.month, item.id)" in routine
    assert "if (item.year !== today.year || item.month !== today.month) return;" not in routine
    assert "Number.isInteger(item.year)" in routine
    assert "Number.isInteger(item.month)" in routine
    assert "Number.isInteger(item.id)" in routine
    assert "item.year > now.year" in routine
    assert "item.year === 2026 && item.month < 11" in routine
    assert "procesando" in routine.lower()
    assert "cekVerificarServidor();" in routine
    assert "lock.releaseLock();" in routine

    # The automatic daily sync must continue to use the actual current month.
    daily = source[end:source.index("function cekActivarSincronizacion()", end)]
    assert "const today = cekTiempo_();" in daily
    assert "cekEnviarMes_(today.year, today.month, null);" in daily


def test_readme_requires_manual_script_update_for_existing_pending_request():
    root = Path(__file__).resolve().parents[1]
    manual = (root / "scripts/google_apps_script/README.md").read_text(encoding="utf-8")
    assert "cekAtenderSolicitudes" in manual
    assert "solicitud #15" in manual
    assert "La publicación del frontend/backend en Vercel" in manual
