def build_health_payload(service_name: str) -> dict[str, str]:
    return {
        "status": "ok",
        "service": service_name,
    }
