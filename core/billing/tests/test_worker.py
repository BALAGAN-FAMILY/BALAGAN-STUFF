import asyncio
import logging

import billing.app as app_module


def test_worker_recovers_after_temporary_database_error(monkeypatch, caplog) -> None:
    stop = asyncio.Event()
    payment_calls = 0
    job_calls = 0

    def process_payment(*args, **kwargs) -> bool:
        nonlocal payment_calls
        payment_calls += 1
        if payment_calls == 1:
            raise RuntimeError("temporary database outage")
        return False

    def process_job(*args, **kwargs) -> bool:
        nonlocal job_calls
        job_calls += 1
        if payment_calls >= 2:
            stop.set()
        return False

    monkeypatch.setattr(app_module, "process_one_pending_payment", process_payment)
    monkeypatch.setattr(app_module, "process_one_job", process_job)

    with caplog.at_level(logging.ERROR, logger="billing.worker"):
        asyncio.run(
            asyncio.wait_for(
                app_module._run_worker(
                    stop,
                    object(),
                    object(),
                    object(),
                    payment_poll_seconds=10,
                    worker_interval_seconds=0.001,
                ),
                timeout=1,
            )
        )

    assert payment_calls == 2
    assert job_calls == 2
    assert "payment reconciliation iteration failed" in caplog.text


def test_worker_still_provisions_when_payment_poll_fails(monkeypatch) -> None:
    stop = asyncio.Event()
    job_calls = 0

    def process_payment(*args, **kwargs) -> bool:
        raise RuntimeError("payment provider unavailable")

    def process_job(*args, **kwargs) -> bool:
        nonlocal job_calls
        job_calls += 1
        stop.set()
        return True

    monkeypatch.setattr(app_module, "process_one_pending_payment", process_payment)
    monkeypatch.setattr(app_module, "process_one_job", process_job)

    asyncio.run(
        app_module._run_worker(
            stop,
            object(),
            object(),
            object(),
            payment_poll_seconds=10,
            worker_interval_seconds=0.001,
        )
    )

    assert job_calls == 1
