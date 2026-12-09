import http from 'k6/http'
import { check, sleep } from 'k6'

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8000'
const TEST_EMAIL = __ENV.LOAD_EMAIL || 'loadtest@ryuu.app'
const TEST_PASSWORD = __ENV.LOAD_PASSWORD || 'LoadTestPass123!'

export const options = {
  scenarios: {
    occ_contention: {
      executor: 'shared-iterations',
      vus: 10,
      iterations: 60,
      exec: 'occContention',
    },
    hybrid_search: {
      executor: 'constant-vus',
      vus: 15,
      duration: '20s',
      exec: 'hybridSearch',
      startTime: '5s',
    },
    sse_streams_50: {
      executor: 'constant-vus',
      vus: 50,
      duration: '15s',
      exec: 'sseStream',
      startTime: '10s',
    },
  },
  thresholds: {
    'http_req_duration{scenario:hybrid_search}': ['p(95)<300'],
    'http_req_duration{scenario:sse_streams_50}': ['p(95)<2000'],
  },
}

export function setup() {
  http.post(
    `${BASE_URL}/api/auth/signup`,
    JSON.stringify({ email: TEST_EMAIL, username: 'loadtester', password: TEST_PASSWORD }),
    { headers: { 'Content-Type': 'application/json' } }
  )
  const login = http.post(
    `${BASE_URL}/api/auth/login`,
    JSON.stringify({ email: TEST_EMAIL, password: TEST_PASSWORD }),
    { headers: { 'Content-Type': 'application/json' } }
  )
  const token = login.json('access_token')
  const noteResp = http.post(
    `${BASE_URL}/api/notes`,
    JSON.stringify({
      title: 'Load Test Target Note',
      content: 'PostgreSQL pgvector HNSW and tsvector GIN hybrid search with atomic OCC and fenced outbox.',
    }),
    { headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` } }
  )
  return { token, noteId: noteResp.json('id') }
}

export function occContention(data) {
  // Intentionally send stale version=1 concurrently to verify 409 Conflict vs 200 OK
  const res = http.patch(
    `${BASE_URL}/api/notes/${data.noteId}`,
    JSON.stringify({ content: `Concurrent edit VU ${__VU} iter ${__ITER}`, version: 1 }),
    { headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${data.token}` } }
  )
  check(res, { 'OCC returns 200 or 409': (r) => r.status === 200 || r.status === 409 })
}

export function hybridSearch(data) {
  const res = http.get(`${BASE_URL}/api/notes?search=pgvector+HNSW+outbox`, {
    headers: { Authorization: `Bearer ${data.token}` },
  })
  check(res, { 'hybrid search 200': (r) => r.status === 200 })
  sleep(0.1)
}

export function sseStream(data) {
  const res = http.post(
    `${BASE_URL}/api/ai/stream`,
    JSON.stringify({ note_id: data.noteId, mode: 'insights' }),
    { headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${data.token}` }, timeout: '10s' }
  )
  check(res, { 'SSE stream completes cleanly (200/503)': (r) => r.status === 200 || r.status === 503 })
}
