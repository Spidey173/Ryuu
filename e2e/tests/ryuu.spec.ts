import { test, expect } from '@playwright/test'

const API_URL = process.env.E2E_API_URL || 'http://localhost:8000'

test.describe('Ryuu End-to-End Production Workflows', () => {
  test('cookie auth flow, CodeMirror OCC conflict, and citation verification warning UI', async ({
    page,
    request,
    context,
  }) => {
    const unique = Date.now()
    const email = `e2e_${unique}@ryuu.app`
    const username = `e2euser${unique}`
    const password = 'StrongPassword123!'

    // 1. User registration via UI -> sets HttpOnly refresh cookie + CSRF cookie, keeps access token in memory only
    await page.goto('/signup')
    await page.getByLabel(/full name/i).fill('E2E Tester')
    await page.getByLabel(/username/i).fill(username)
    await page.getByLabel(/email address/i).fill(email)
    await page.getByLabel(/password/i).fill(password)
    await page.getByRole('button', { name: /create account|sign up/i }).click()
    await expect(page).toHaveURL(/\/(dashboard|notes)/)

    // Verify no tokens are stored in localStorage
    const storedTokens = await page.evaluate(() => ({
      access: localStorage.getItem('ryuu_token'),
      refresh: localStorage.getItem('ryuu_refresh_token'),
    }))
    expect(storedTokens.access).toBeNull()
    expect(storedTokens.refresh).toBeNull()

    // Verify HttpOnly refresh cookie and CSRF cookie exist
    const cookies = await context.cookies()
    const refreshCookie = cookies.find((c) => c.name === 'ryuu_refresh_token')
    const csrfCookie = cookies.find((c) => c.name === 'ryuu_csrf_token')
    expect(refreshCookie?.httpOnly).toBe(true)
    expect(refreshCookie?.sameSite).toBe('Strict')
    expect(csrfCookie?.value).toBeTruthy()

    // Reload page -> silent cookie refresh restores authenticated session
    await page.reload()
    await expect(page).toHaveURL(/\/(dashboard|notes)/)

    // 2. Authenticate via API context to test note CRUD, outbox indexing, OCC, and cookie rotation
    const loginResp = await request.post(`${API_URL}/api/auth/login`, {
      data: { email, password },
    })
    expect(loginResp.status()).toBe(200)
    const { access_token: accessToken } = await loginResp.json()

    const createResp = await request.post(`${API_URL}/api/notes`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: {
        title: 'PostgreSQL Outbox Architecture',
        content: 'We use SELECT FOR UPDATE SKIP LOCKED with 120s worker leases for durable embedding indexing.',
      },
    })
    expect(createResp.status()).toBe(201)
    const note = await createResp.json()
    expect(note.version).toBe(1)

    // 3. Open CodeMirror editor and verify OCC conflict modal triggers on stale version
    await page.goto(`/notes/${note.id}`)
    const cmEditor = page.getByTestId('codemirror-editor')
    await expect(cmEditor).toBeVisible()

    // Simulate a concurrent edit in another session advancing the server version to 2
    const concurrentUpdateResp = await request.patch(`${API_URL}/api/notes/${note.id}`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      data: {
        content: 'Concurrent server edit from another session (v2).',
        version: 1,
      },
    })
    expect(concurrentUpdateResp.status()).toBe(200)
    const serverUpdated = await concurrentUpdateResp.json()
    expect(serverUpdated.version).toBe(2)

    // Edit locally in CodeMirror (still holding stale version 1) and trigger save -> 409 ConflictModal
    const cmContent = cmEditor.locator('.cm-content')
    await cmContent.click()
    await page.keyboard.type(' Local stale edit.')
    await page.keyboard.press('Control+s')

    const conflictHeading = page.getByText('CONCURRENT EDIT CONFLICT DETECTED')
    await expect(conflictHeading).toBeVisible()
    await expect(page.getByText(/Server v2 vs Your v1/i)).toBeVisible()

    // Resolve via Merge & Keep Both and confirm modal closes cleanly
    await page.getByRole('button', { name: /Merge & Keep Both/i }).click()
    await expect(conflictHeading).toBeHidden()

    // 4. Citation Warning UI: mock /api/ai/ask-vault returning an unsupported claim and verify warning banner
    await page.route('**/api/ai/ask-vault', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          answer: 'Ryuu uses SKIP LOCKED [Chunk: c1]. It also runs on quantum GPUs.',
          action_items: [],
          sources: [
            {
              chunk_id: 'c1',
              note_id: note.id,
              title: note.title,
              chunk_index: 0,
              chunk_text: 'We use SELECT FOR UPDATE SKIP LOCKED.',
              score: 0.92,
              vector_similarity: 0.9,
              lexical_score: 0.8,
            },
          ],
          verification: {
            verifier: 'nli_heuristic',
            faithfulness_score: 0.5,
            has_unsupported_claims: true,
            unsupported_claims: ['It also runs on quantum GPUs.'],
            claims: [],
          },
        }),
      })
    })

    await page.keyboard.press('Control+j')
    const copilotInput = page.getByPlaceholder(/Ask your vault anything/i)
    await copilotInput.fill('How does indexing work?')
    await page.getByRole('button', { name: /QUERY/i }).click()

    const banner = page.getByTestId('citation-verification-banner')
    await expect(banner).toBeVisible()
    await expect(banner).toContainText('Unsupported claims detected')
    await expect(banner).toContainText('It also runs on quantum GPUs.')
  })
})
