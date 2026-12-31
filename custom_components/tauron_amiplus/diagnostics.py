"""Return local status without refreshing the portal or exposing identifiers."""


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    return {
        "last_update_success": coordinator.last_update_success,
        "service_status": coordinator.service_status,
        "retry_at": coordinator.retry_at,
        "using_cache": coordinator.using_cache,
        "cached_value_keys": sorted(coordinator.data),
        "available_values": sorted(coordinator.data)
        if coordinator.last_update_success or coordinator.using_cache
        else [],
        "last_attempt_at": coordinator.last_attempt_at,
        "last_success_at": coordinator.last_success_at,
        "last_handled_failure": coordinator.last_failure,
        "consecutive_handled_failures": coordinator.failures,
        "statistics": coordinator.import_status,
        "unavailable_reports": coordinator.report_errors,
        "report_error_details": coordinator.report_error_details,
        "poll_interval_minutes": int(coordinator.update_interval.total_seconds() / 60),
        "series_progress": (coordinator.progress or {}).get("series", {}),
        "login": coordinator.portal.account.diagnostics(),
        "archived_balance_days": len((coordinator.progress or {}).get("balances", {})),
    }
