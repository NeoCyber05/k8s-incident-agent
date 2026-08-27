import { useEffect } from 'react';

export function useEventStream(topics: string[], onEvent: (eventType: string, data: any) => void) {
  useEffect(() => {
    if (typeof EventSource === 'undefined') {
      return;
    }

    const topicsParam = topics.join(',');
    const url = `/api/v1/stream?topics=${encodeURIComponent(topicsParam)}`;
    const eventSource = new EventSource(url);

    const handleMessage = (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data);
        onEvent(e.type || 'message', data);
      } catch (err) {
        // Heartbeat or malformed
      }
    };

    eventSource.addEventListener('alert.updated', handleMessage);
    eventSource.addEventListener('rca.updated', handleMessage);
    eventSource.addEventListener('notification.updated', handleMessage);
    eventSource.addEventListener('message', handleMessage);

    return () => {
      eventSource.close();
    };
  }, [topics.join(',')]);
}
