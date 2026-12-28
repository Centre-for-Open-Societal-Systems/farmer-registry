import asyncio
import sys
from unittest.mock import AsyncMock, Mock

import pytest

pytest.importorskip("openg2p_registry_core")

from openg2p_registry_farmer_extension import farmer_notice_publish as notices


@pytest.mark.parametrize("topic", sorted(notices.FARMER_NOTICE_TOPICS))
def test_notice_publisher_forwards_only_canonical_farmer_ids(monkeypatch, topic):
    send = AsyncMock()
    monkeypatch.setattr(notices.WebsubHelper, "publish", send)
    publisher = object.__new__(notices.FarmerNoticePublisher)

    for farmer_id in ("FR-000000000001", "TEMP-abc", "FR-１２３４５６７８９０"):
        asyncio.run(publisher.publish(topic, {"farmer_id": farmer_id, "farmer_reference": {"farmer_id": farmer_id}}))
    asyncio.run(publisher.publish(topic, None))
    send.assert_not_called()

    valid = {"farmer_id": "FR-0000000001", "farmer_reference": {"farmer_id": "FR-0000000001"}}
    asyncio.run(publisher.publish(topic, valid))
    send.assert_called_once_with(topic, valid)


def test_profile_rejects_a_malformed_nested_farmer_id(monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(notices.WebsubHelper, "publish", send)
    publisher = object.__new__(notices.FarmerNoticePublisher)
    asyncio.run(publisher.publish("farmer-registry.farmer-profile.v1", {
        "farmer_id": "FR-0000000001",
        "farmer_reference": {"farmer_id": "FR-000000000001"},
    }))
    send.assert_not_called()


def test_worker_uses_farmer_notice_publisher_and_passes_through_other_topics(monkeypatch):
    from openg2p_fastapi_common.context import component_registry

    send = AsyncMock()
    monkeypatch.setattr(notices.WebsubHelper, "publish", send)
    monkeypatch.setitem(sys.modules, "openg2p_registry_celery_worker.app", Mock())
    previous = list(component_registry)
    try:
        component_registry[:] = []
        notices.WebsubHelper()
        notices.install()
        publisher = notices.WebsubHelper.get_component()
        assert isinstance(publisher, notices.FarmerNoticePublisher)
        notices.install()
        assert list(component_registry) == [publisher]
        payload = {"unrelated": True}
        asyncio.run(publisher.publish("another-topic", payload))
        send.assert_called_once_with("another-topic", payload)
    finally:
        component_registry[:] = previous


def test_the_platform_s_publish_job_completes_for_a_held_and_a_sent_notice(monkeypatch):
    """The worker runs `asyncio.run(helper.publish(...))`: a held notice must be awaitable too."""
    worker = pytest.importorskip("openg2p_registry_celery_worker.tasks.outgest_data_publish_worker")
    hub = AsyncMock()
    monkeypatch.setattr(notices.WebsubHelper, "_post", hub)
    publisher = object.__new__(notices.FarmerNoticePublisher)
    monkeypatch.setattr(worker.WebsubHelper, "get_component", classmethod(lambda cls: publisher))
    topic = "farmer-registry.farmer-profile.changed.v1"
    session = Mock(get=Mock(return_value=Mock(websub_topic=topic)))

    worker._publish_content(session, "topic-1", {"farmer_id": "TEMP-abc"})
    hub.assert_not_awaited()
    worker._publish_content(session, "topic-1", {"farmer_id": "FR-0000000001"})
    hub.assert_awaited_once()
    assert hub.await_args.args[0]["hub.topic"] == topic
