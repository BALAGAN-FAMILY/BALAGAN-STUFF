from __future__ import annotations

from control_plane.models import TrafficCounter

from .helpers import capability_payload, seeded_service


def test_absolute_traffic_reports_are_idempotent_and_survive_counter_reset(
    session_factory,
) -> None:
    service, node_id, session = seeded_service(session_factory, "test-xhttp")
    user, _token = service.create_user()

    def report(
        sequence: int,
        upload: int,
        download: int,
        epoch: str = "00000000-0000-4000-8000-000000000099",
    ) -> None:
        service.update_traffic_report(
            node_id,
            {
                "sequence": sequence,
                "counter_epoch": epoch,
                "samples": [
                    {
                        "inbound_instance_id": "test-xhttp",
                        "user_id": user.id,
                        "upload_bytes": upload,
                        "download_bytes": download,
                    }
                ],
            },
        )

    report(1, 100, 200)
    assert service.user_traffic(user.id) == (100, 200)

    report(1, 999, 999)
    assert service.user_traffic(user.id) == (100, 200)

    report(2, 130, 260)
    assert service.user_traffic(user.id) == (130, 260)

    report(3, 5, 7)
    assert service.user_traffic(user.id) == (135, 267)

    # A reinstalled Node Agent starts a new epoch and may restart at sequence 1.
    report(1, 8, 10, epoch="00000000-0000-4000-8000-000000000100")
    assert service.user_traffic(user.id) == (138, 270)
    assert session.query(TrafficCounter).count() == 1
    session.close()


def test_traffic_is_summed_across_nodes_for_one_subscription(session_factory) -> None:
    service, first_node_id, session = seeded_service(
        session_factory, "first-xhttp"
    )
    subscription, _token = service.create_user()
    second_node = service.register_node("second-node")
    service.update_capabilities(
        second_node.id, capability_payload("second-xhttp")
    )

    for node_id, instance_id, upload, download, epoch in (
        (first_node_id, "first-xhttp", 100, 200, "epoch-first"),
        (second_node.id, "second-xhttp", 30, 40, "epoch-second"),
    ):
        service.update_traffic_report(
            node_id,
            {
                "sequence": 1,
                "counter_epoch": epoch,
                "samples": [
                    {
                        "inbound_instance_id": instance_id,
                        "user_id": subscription.id,
                        "upload_bytes": upload,
                        "download_bytes": download,
                    }
                ],
            },
        )

    assert service.user_traffic(subscription.id) == (130, 240)
    assert session.query(TrafficCounter).count() == 2
    session.close()
