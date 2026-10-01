import { afterEach, describe, expect, it, vi } from 'vitest';
import { deleteItem, getInventoryToken, InventoryApiError, listItems, saveItem, setInventoryToken } from './api';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
  );
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe('inventory api', () => {
  it('reads without a token', async () => {
    const fetchMock = mockFetch(200, [{ id: 'CAM-01' }]);
    await listItems('devices');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/its/inventory/devices');
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
  });

  it('writes with the bearer token and JSON body', async () => {
    setInventoryToken(' secret ');
    const fetchMock = mockFetch(201, { revision: 3, item: { id: 'CAM-10' } });
    const result = await saveItem('devices', 'CAM-10', { type: 'camera' }, true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/its/inventory/devices/CAM-10');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ Authorization: 'Bearer secret', 'Content-Type': 'application/json' });
    expect(result.revision).toBe(3);
  });

  it('surfaces conflict dependents', async () => {
    mockFetch(409, { detail: { message: 'port 1 on SW-01 is used by CAM-01', dependents: ['CAM-01'] } });
    const error = await saveItem('devices', 'X', {}, true).catch((err) => err);
    expect(error).toBeInstanceOf(InventoryApiError);
    expect(error.status).toBe(409);
    expect(error.dependents).toEqual(['CAM-01']);
    expect(error.message).toContain('CAM-01');
  });

  it('flattens FastAPI validation errors', async () => {
    mockFetch(422, { detail: [{ loc: ['body', 'port'], msg: 'Field required' }] });
    const error = await saveItem('devices', 'X', {}, true).catch((err) => err);
    expect(error.message).toBe('port: Field required');
  });

  it('omits the path prefix when a validation error has no field location', async () => {
    mockFetch(422, { detail: [{ loc: ['body'], msg: 'Invalid body' }, { loc: ['body', 'port'], msg: 'Field required' }] });
    const error = await saveItem('devices', 'X', {}, true).catch((err) => err);
    expect(error.message).toBe('Invalid body; port: Field required');
  });

  it('ignores malformed conflict details', async () => {
    mockFetch(409, { detail: { message: 42, dependents: 'CAM-01' } });
    const error = await saveItem('devices', 'X', {}, true).catch((err) => err);
    expect(error.message).not.toBe('42');
    expect(error.dependents).toEqual([]);
  });

  it('resolves an empty response body', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(deleteItem('devices', 'CAM-01')).resolves.toBeUndefined();
  });

  it('returns an empty token when localStorage throws', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied');
    });
    expect(getInventoryToken()).toBe('');
    vi.restoreAllMocks();
  });

  it('does not throw when localStorage cannot be written', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota');
    });
    expect(() => setInventoryToken('abc')).not.toThrow();
    vi.restoreAllMocks();
  });
});
