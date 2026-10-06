from sqlalchemy import select

from control_plane.crypto import ConfigCipher
from control_plane.delivery import delivery_status
from control_plane.models import Command
from control_plane.services import CoreService

from .helpers import TEST_FERNET_KEY, capability_payload


def test_delivery_waits_for_configs_and_edge_ack(session_factory, settings):
    settings = settings.model_copy(update={"subscription_replica_node_name": "edge"})
    with session_factory() as session:
        service = CoreService(
            session,
            public_url=settings.public_url,
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        edge = service.register_node("edge")
        source = service.register_node("source")
        service.update_capabilities(str(source.id), capability_payload("source-grpc"))
        user, _ = service.create_user()
        assert delivery_status(session, service, settings, user)["ready"] is False
        command = session.scalar(select(Command).where(Command.node_id == source.id))
        service.apply_command_result(
            str(source.id),
            {
                "command_id": command.id,
                "status": "succeeded",
                "applied_revision": command.desired_revision,
                "effects": [
                    {"inbound_instance_id": "source-grpc", "status": "applied"}
                ],
                "client_configs": [
                    {
                        "inbound_instance_id": "source-grpc",
                        "config_type": "uri",
                        "media_type": "text/uri-list",
                        "content": "vless://test@source.example:443#test",
                        "content_hash": "sha256:synthetic-delivery-test",
                    }
                ],
            },
        )
        assert delivery_status(session, service, settings, user)["ready"] is False
        replica = session.scalar(
            select(Command)
            .where(Command.node_id == edge.id)
            .order_by(Command.id.desc())
        )
        replica.status = "succeeded"
        session.commit()
        assert delivery_status(session, service, settings, user)["ready"] is True
        user.expires_at = None
        user.token.token_hash = "b" * 64
        session.commit()
        assert delivery_status(session, service, settings, user)["ready"] is False
