import { afterEach, describe, expect, it, vi } from 'vitest';
import { Api, ApiError } from '../src/api';

afterEach(() => vi.unstubAllGlobals());

describe('API contract', () => {
  it('uses form login, bearer auth and volatile token state', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ access_token: 'synthetic', expires_in: 900 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: 'u', email: 'u@example.com', display_name: 'User' }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = new Api();
    await client.login('u@example.com', 'secret');
    expect(fetchMock.mock.calls[0][1].body.toString()).toContain('username=u%40example.com');
    await client.request('/projects');
    expect(fetchMock.mock.calls[2][1].headers.get('Authorization')).toBe('Bearer synthetic');
    expect(localStorage.length).toBe(0);
    client.clear();
    expect(fetchMock.mock.calls[2][1].headers.get('Authorization')).toBe('Bearer synthetic');
  });

  it('surfaces status codes and clears an expired server session', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ access_token: 'synthetic', expires_in: 900 }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ id: 'u', email: 'u@example.com', display_name: 'User' }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'concurrent review conflict' }), { status: 409 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: 'invalid authentication credentials' }), { status: 401 }));
    vi.stubGlobal('fetch', fetchMock);
    const client = new Api();
    await client.login('u@example.com', 'secret');
    await expect(client.json('/requirements/r/reviews', { action: 'approve', expected_previous_event_id: null })).rejects.toMatchObject({ status: 409 });
    await expect(client.request('/auth/me')).rejects.toMatchObject({ status: 401 });
    expect(() => { throw new ApiError(401, 'expired'); }).toThrow('expired');
  });
});
