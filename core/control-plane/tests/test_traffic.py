from __future__ import annotations

from control_plane.models import TrafficCounter

from .helpers import seeded_service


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
