import { expect, request, test, type APIRequestContext, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

type Identity = { id: string; email: string; password: string; token: string };
const apiUrl = 'http://127.0.0.1:8001';

async function identity(client: APIRequestContext, suffix: string): Promise<Identity> {
  const email = `p13-${suffix}-${randomUUID()}@example.com`;
  const password = `P13-synthetic-${randomUUID()}`;
  const registered = await client.post('/auth/register', { data: { email, display_name: suffix, password } });
  expect(registered.status()).toBe(201);
  const user = await registered.json();
  const tokenResponse = await client.post('/auth/token', { form: { username: email, password } });
  expect(tokenResponse.ok()).toBeTruthy();
  const token = (await tokenResponse.json()).access_token;
  return { id: user.id, email, password, token };
}

async function auth(client: APIRequestContext, who: Identity, method: 'post' | 'delete', path: string, data?: object) {
  return client[method](path, { headers: { Authorization: `Bearer ${who.token}` }, ...(data ? { data } : {}) });
}

async function signIn(page: Page, who: Identity) {
  await page.goto('/');
  await page.getByLabel('Email').fill(who.email);
  await page.getByLabel('Password').fill(who.password);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Projects' })).toBeVisible();
}

test('real local upload, query, citation, reviewer and viewer journey', async ({ page }) => {
  const client = await request.newContext({ baseURL: apiUrl });
  let owner: Identity | undefined;
  let projectId: string | undefined;
  try {
    owner = await identity(client, 'owner');
    const reviewer = await identity(client, 'reviewer');
    const secondReviewer = await identity(client, 'reviewer2');
    const viewer = await identity(client, 'viewer');
    const organizationResponse = await auth(client, owner, 'post', '/organizations', { name: 'P13 disposable', slug: `p13-${randomUUID()}` });
    expect(organizationResponse.status()).toBe(201);
    const organization = await organizationResponse.json();
    await signIn(page, owner);
    const projectSlug = `p13-${randomUUID()}`;
    await page.getByLabel('Project name').fill('P13 synthetic review');
    await page.getByLabel('Slug').fill(projectSlug);
    await page.getByRole('button', { name: 'Create project' }).click();
    await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible();
    const listed = await client.get('/projects', { headers: { Authorization: `Bearer ${owner.token}` } });
    projectId = (await listed.json()).find((item: { slug: string }) => item.slug === projectSlug).id;
    for (const who of [reviewer, secondReviewer, viewer]) {
      expect((await auth(client, owner, 'post', `/organizations/${organization.id}/members`, { user_id: who.id, role: 'member' })).status()).toBe(201);
      expect((await auth(client, owner, 'post', `/projects/${projectId}/members`, { user_id: who.id, role: who === viewer ? 'viewer' : 'reviewer' })).status()).toBe(201);
    }

    await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible();
    await page.getByLabel('Title').fill('Damaged PDF');
    await page.getByLabel('File').setInputFiles(join(fileURLToPath(new URL('.', import.meta.url)), '../fixtures/failed.pdf'));
    await page.getByRole('button', { name: 'Upload document' }).click();
    await expect(page.getByRole('alert').first()).toBeVisible({ timeout: 90_000 });
    await expect(page.getByText(/PDF_MALFORMED/).first()).toBeVisible();
    await page.getByLabel('Title').fill('Synthetic pressure specification');
    await page.getByLabel('File').setInputFiles(join(fileURLToPath(new URL('.', import.meta.url)), '../fixtures/synthetic.pdf'));
    await page.getByRole('button', { name: 'Upload document' }).click();
    await expect(page.getByText('Synthetic pressure specification')).toBeVisible();
    await expect(page.getByText(/Parsed pages: 1/)).toBeVisible({ timeout: 90_000 });

    const documentsResponse = await client.get(`/projects/${projectId}/documents`, { headers: { Authorization: `Bearer ${owner.token}` } });
    const documents = await documentsResponse.json();
    const validDocument = documents.find((item: { title: string }) => item.title === 'Synthetic pressure specification');
    expect(validDocument).toBeTruthy();
    const versionsResponse = await client.get(`/documents/${validDocument!.id}/versions`, { headers: { Authorization: `Bearer ${owner.token}` } });
    const versionId = (await versionsResponse.json())[0].id;
    const extracted = await auth(client, owner, 'post', `/projects/${projectId}/document-versions/${versionId}/requirements/extract`);
    expect(extracted.ok()).toBeTruthy();
    const startIndex = page.getByRole('button', { name: 'Start indexing' });
    if (await startIndex.isVisible()) await startIndex.click();
    let indexState = 'queued';
    for (let attempt = 0; attempt < 40; attempt++) {
      const response = await client.get(`/document-versions/${versionId}/indexing-status`, { headers: { Authorization: `Bearer ${owner!.token}` } });
      indexState = (await response.json()).status;
      if (indexState === 'ready') break;
      await page.waitForTimeout(2000);
    }
    expect(indexState).toBe('ready');
    await page.getByRole('button', { name: /^query$/i }).click();
    await page.getByLabel('Question').fill('What is the maximum operating pressure?');
    await page.getByRole('button', { name: 'Submit query' }).click();
    await expect(page.getByText('Answer state: success')).toBeVisible({ timeout: 60_000 });
    await page.getByRole('button', { name: /Open source PDF page 1/ }).first().click();
    await expect(page.getByText('Full parsed source page:')).toBeVisible();
    await expect(page.getByText(/The maximum operating pressure shall be 10 bar/).last()).toBeVisible();
    await expect(page.getByRole('link', { name: 'Open original PDF page 1' })).toBeVisible();
    await page.getByText('Preview original PDF page').click();
    await expect(page.getByTitle('Original PDF page 1')).toBeVisible();
    await page.getByText('Preview original PDF page').click();
    await page.screenshot({ path: 'test-results/p13-citation-desktop.png', fullPage: true });

    await page.getByRole('button', { name: 'Sign out' }).click();
    await signIn(page, reviewer);
    await page.getByRole('button', { name: 'P13 synthetic review' }).click();
    await page.getByRole('button', { name: /^requirements$/i }).click();
    await page.getByRole('button', { name: /maximum operating pressure/i }).first().click();
    await expect(page.getByRole('button', { name: 'Approve' })).toBeVisible();
    const rowsResponse = await client.get(`/projects/${projectId}/requirements`, { headers: { Authorization: `Bearer ${secondReviewer.token}` } });
    const rows = await rowsResponse.json();
    expect(rows.length).toBeGreaterThan(0);
    const competing = await auth(client, secondReviewer, 'post', `/requirements/${rows[0].id}/reviews`, { action: 'approve', expected_previous_event_id: null });
    expect(competing.ok()).toBeTruthy();
    await page.getByRole('button', { name: 'Approve' }).click();
    await expect(page.getByText(/Another reviewer changed this requirement/)).toBeVisible();
    await expect(page.getByText(/approve by/)).toBeVisible();
    await page.getByLabel('Reason (required for edit or reject)').fill('Corrected by reviewer');
    await page.getByRole('button', { name: 'Save edit' }).click();
    await expect(page.getByText('Review saved.')).toBeVisible();
    await page.screenshot({ path: 'test-results/p13-review-desktop.png', fullPage: true });
    await page.getByRole('button', { name: 'Download labelled CSV' }).click();

    await page.getByRole('button', { name: 'Sign out' }).click();
    await signIn(page, viewer);
    await page.getByRole('button', { name: 'P13 synthetic review' }).click();
    await expect(page.getByRole('button', { name: 'Upload document' })).toHaveCount(0);
    await page.getByRole('button', { name: /^requirements$/i }).click();
    await page.getByRole('button', { name: /maximum operating pressure/i }).first().click();
    await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0);
    const denied = await auth(client, viewer, 'post', `/requirements/${rows[0].id}/reviews`, { action: 'approve', expected_previous_event_id: null });
    expect(denied.status()).toBe(403);
    await page.getByRole('button', { name: /^evaluation$/i }).click();
    await expect(page.getByText('0/7').first()).toBeVisible();
    await page.screenshot({ path: 'test-results/p13-desktop.png', fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: 'test-results/p13-narrow.png', fullPage: true });
    await page.getByRole('button', { name: 'Sign out' }).focus();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Projects' })).toBeFocused();

    await page.goto('http://127.0.0.1:5174');
    await page.getByLabel('Email').fill(viewer.email);
    await page.getByLabel('Password').fill(viewer.password);
    await page.getByRole('button', { name: 'Sign in' }).click();
    await page.getByRole('button', { name: 'P13 synthetic review' }).click();
    await page.getByRole('button', { name: /^query$/i }).click();
    await page.getByLabel('Question').fill('What is the maximum operating pressure?');
    await page.getByRole('button', { name: 'Submit query' }).click();
    await expect(page.getByText(/Provider unavailable or failed/)).toBeVisible({ timeout: 60_000 });
  } finally {
    if (owner && projectId) {
      const cleanup = await auth(client, owner, 'delete', `/projects/${projectId}`);
      expect(cleanup.status()).toBe(202);
    }
    await client.dispose();
  }
});
