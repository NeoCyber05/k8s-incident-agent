import '@testing-library/jest-dom';
import { configure } from '@testing-library/react';

// The full suite runs files in parallel; a cold first render of a heavy page can
// exceed the 1s default under load, so give async queries more headroom.
configure({ asyncUtilTimeout: 3000 });

class MockEventSource {
  url: string;
  constructor(url: string) {
    this.url = url;
  }
  addEventListener() {}
  removeEventListener() {}
  close() {}
}

if (typeof globalThis.EventSource === 'undefined') {
  (globalThis as any).EventSource = MockEventSource;
}
