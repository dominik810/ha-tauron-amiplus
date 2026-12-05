"""Return local status without refreshing the portal or exposing identifiers."""


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    return {
        "last_update_success": coordinator.last_update_success,
        "available_values": sorted(coordinator.data),
        "statistics": coordinator.import_status,
        "unavailable_reports": coordinator.report_errors,
        "report_error_details": coordinator.report_error_details,
        "poll_interval_minutes": int(coordinator.update_interval.total_seconds() / 60),
        "series_progress": (coordinator.progress or {}).get("series", {}),
        "archived_balance_days": len((coordinator.progress or {}).get("balances", {})),
    }
