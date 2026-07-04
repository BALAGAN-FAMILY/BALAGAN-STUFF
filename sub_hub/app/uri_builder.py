"""
Построение VLESS URI из данных ноды.

Формат:
  vless://{xray_uuid}@{host}:{xray_port}
    ?security=reality
    &sni={reality_sni}
    &pbk={reality_pbk}
    &sid={reality_sid}
    &fp={reality_fp}
    &flow={flow}
    &encryption=none
    &type=tcp
    #{display_name}

display_name URL-кодируется, чтобы эмодзи и кириллица передавались корректно.
"""
from urllib.parse import quote

from app.backend_client import NodeData


def build_vless_uri(node: NodeData) -> str:
    params = (
        "security=reality"
        f"&sni={node.reality_sni}"
        f"&pbk={node.reality_pbk}"
        f"&sid={node.reality_sid}"
        f"&fp={node.reality_fp}"
        f"&flow={node.flow}"
        "&encryption=none"
        "&type=tcp"
    )
    fragment = quote(node.display_name, safe="")
    return f"vless://{node.xray_uuid}@{node.host}:{node.xray_port}?{params}#{fragment}"
