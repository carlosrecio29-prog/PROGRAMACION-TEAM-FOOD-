"""Regresión de navegación y carga mensual por Google Sheets, sin Excel."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
NAV = (ROOT / "frontend/src/app/navigation.js").read_text(encoding="utf-8")
APP = (ROOT / "frontend/src/App.jsx").read_text(encoding="utf-8")
SHELL = (ROOT / "frontend/src/app/AppShell.jsx").read_text(encoding="utf-8")
PAGE = (ROOT / "frontend/src/components/MonthlyOrdersSync.jsx").read_text(encoding="utf-8")
API = (ROOT / "frontend/src/api.js").read_text(encoding="utf-8")


def test_admin_group_replaced_with_monthly_order_import():
    assert 'label: "Administración"' not in NAV
    assert 'label: "Cargar órdenes del mes"' in NAV
    assert '{ id: "monthlyOrders", label: "Cargar OT desde Google Sheets"' in NAV
    assert '{ id: "imports", label: "Cargar Excel"' in NAV
    assert '{ id: "pending", label: "Completar datos"' in NAV
    assert 'monthlyOrders: ["Cargar órdenes del mes"' in NAV
    assert 'type === "Cargar órdenes del mes"' in SHELL


def test_app_renders_page_in_new_route_and_preserves_existing_pages():
    assert 'import MonthlyOrdersSync from "./components/MonthlyOrdersSync";' in APP
    assert 'view === "monthlyOrders"' in APP
    assert 'onOpenPmp={() => navigate("pmp")}' in APP
    assert 'accessRole={accessRole}' in APP
    assert 'view === "imports"' in APP
    assert 'view === "pending"' in APP


def test_new_monthly_button_uses_existing_push_agent_not_dead_excel_endpoints():
    assert 'syncGoogleSheetNow(year, month)' in PAGE
    assert 'getSheetSyncStatus(year, month)' in PAGE
    assert 'getV2Dashboard(year, month)' in PAGE
    assert 'Number(request?.id) !== Number(requestId)' in PAGE
    assert 'request.estado === "COMPLETADA"' in PAGE
    assert 'request.estado === "ERROR"' in PAGE
    assert 'onOpenPmp' in PAGE
    assert 'accessRole === "admin"' in PAGE
    assert 'disabled={!canImport}' in PAGE
    assert 'BASE DE DATOS' in PAGE
    assert 'OPERACIÓN' in PAGE
    assert '/api/v2/import-monthly-calendar' not in PAGE
    assert '/api/v2/import-maintenance' not in PAGE
    assert 'type="file"' not in PAGE


def test_api_still_targets_requested_month_not_fixed_december():
    assert 'new URLSearchParams({year,month})' in API
    assert 'method:"POST"' in API
