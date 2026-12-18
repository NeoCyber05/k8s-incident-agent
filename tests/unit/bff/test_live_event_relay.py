import asyncio

from k8s_incident_agent.bff.sse import SSEBroadcaster


def test_publish_nowait_reaches_subscribers_without_awaiting():
    broadcaster = SSEBroadcaster()
    queue: asyncio.Queue = asyncio.Queue()
    broadcaster._subscribers.add(queue)

    broadcaster.publish_nowait("incident.updated", {"incident_id": "i-1"})

    assert queue.get_nowait()["event"] == "incident.updated"
