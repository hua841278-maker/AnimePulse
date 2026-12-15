/* global __ENV, __ITER */
import http from 'k6/http'
import { check } from 'k6'
import { Counter, Trend } from 'k6/metrics'

const base = 'http://api:3001'
const paths = ['list', 'detail', 'search', 'sitemap']
const meters = Object.fromEntries(paths.map(path => [path, {
    latency: new Trend(`read_${path}_ms`, true),
    count: new Counter(`read_${path}_requests`),
    failures: new Counter(`read_${path}_failures`),
}]))

export const options = {
    scenarios: {
        mixed: {
            executor: 'constant-vus',
            vus: Number(__ENV.LOAD_VUS),
            duration: `${Number(__ENV.LOAD_SECONDS)}s`,
            gracefulStop: '5s',
        },
    },
    summaryTrendStats: ['med', 'p(95)'],
}

function read(path, endpoint, goodResponse) {
    const response = http.get(base + endpoint, { tags: { name: path }, timeout: '5s', redirects: 0 })
    const { count, latency, failures } = meters[path]
    count.add(1)
    latency.add(response.timings.duration)
    const passed = check(response, {
        [`${path} fixture response`]: r => {
            try {
                return r.status === 200 && goodResponse(r)
            } catch {
                return false
            }
        },
    })
    failures.add(passed ? 0 : 1)
}

export default function () {
    const slug = `load-bench-${String((__ITER % 20) + 1).padStart(5, '0')}`
    read('list', '/api/articles', r => r.json('articles').length === 60)
    read('detail', '/api/articles/' + slug, r => r.json('article.slug') === slug)
    read('search', '/api/search?q=winter%20premiere&lang=en&limit=12', r => r.json('results').length === 12)
    read('sitemap', '/sitemap.xml', r => r.body.includes('<urlset') && r.body.includes('load-bench-'))
}

export function handleSummary(data) {
    const m = data.metrics
    const timing = values => ({ p50_ms: values.med, p95_ms: values['p(95)'] })
    const output = {
        ...timing(m.http_req_duration.values),
        rps: m.http_reqs.values.rate,
        success_rps: m.checks.values.passes / (data.state.testRunDurationMs / 1000),
        requests: m.http_reqs.values.count,
        failed_checks: m.checks.values.fails,
        paths: Object.fromEntries(paths.map(path => [path, {
            ...timing(m[`read_${path}_ms`].values),
            requests: m[`read_${path}_requests`].values.count,
            failed_checks: m[`read_${path}_failures`].values.count,
        }])),
    }
    return { stdout: 'ANIMEPULSE_LOAD=' + JSON.stringify(output) + '\n' }
}
