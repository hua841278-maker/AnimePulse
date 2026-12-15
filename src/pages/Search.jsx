import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import SEOHead from '../components/SEOHead'
import ArticleCard from '../components/ArticleCard'
import Sidebar from '../components/Sidebar'
import { useLang } from '../context/LanguageContext'
import { useSearch } from '../context/SearchContext'
import { API_BASE } from '../config'
import './Search.css'

const copy = {
    zh: {
        title: '搜索资讯',
        description: '搜索 AnimePulse 的动漫新闻、排行榜、影色情报、漫画资讯和行业动态。',
        emptyTitle: '没有找到相关资讯',
        emptyBody: '换一个动画名、角色名、作品名或关键词再试试。',
        prompt: '输入关键词搜索动漫资讯。',
        resultsFor: '搜索结果',
        loading: '正在搜索...',
    },
    en: {
        title: 'Search News',
        description: 'Search AnimePulse anime news, rankings, reviews, manga updates and industry coverage.',
        emptyTitle: 'No matching articles found',
        emptyBody: 'Try another anime title, character name, studio or topic.',
        prompt: 'Enter a keyword to search anime news.',
        resultsFor: 'Results for',
        loading: 'Searching...',
    },
    ja: {
        title: 'ニュース検索',
        description: 'AnimePulse のアニメニュース、ランキング、レビュー、漫画情報を検索します。',
        emptyTitle: '関連記事が見つかりません',
        emptyBody: '作品名、キャラクター名、スタジオ名などで再検索してください。',
        prompt: 'キーワードを入力して検索してください。',
        resultsFor: '検索結果',
        loading: '検索中...',
    },
    ko: {
        title: '뉴스 검색',
        description: 'AnimePulse의 애니메이션 뉴스, 순위, 리뷰, 만화 소식을 검색합니다.',
        emptyTitle: '관련 기사를 찾지 못했습니다',
        emptyBody: '작품명, 캐릭터명, 스튜디오명 또는 주제를 다시 검색해 보세요.',
        prompt: '키워드를 입력해 애니메이션 뉴스를 검색하세요.',
        resultsFor: '검색 결과',
        loading: '검색 중...',
    },
}

function Search() {
    const { lang } = useLang()
    const { setSearchQuery } = useSearch()
    const [searchParams] = useSearchParams()
    const query = (searchParams.get('q') || '').trim()
    const text = copy[lang] || copy.en
    const [results, setResults] = useState([])
    const [loading, setLoading] = useState(false)
    const [error, setError] = useState('')

    const title = useMemo(() => (
        query ? `${text.resultsFor}: ${query}` : text.title
    ), [query, text])

    useEffect(() => {
        setSearchQuery(query)
    }, [query, setSearchQuery])

    useEffect(() => {
        if (!query) {
            setResults([])
            setLoading(false)
            setError('')
            return
        }

        const controller = new AbortController()
        const params = new URLSearchParams({ q: query, lang, limit: '36' })
        setLoading(true)
        setError('')

        fetch(`${API_BASE}/api/search?${params}`, { signal: controller.signal })
            .then(res => {
                if (!res.ok) throw new Error(`Search failed: ${res.status}`)
                return res.json()
            })
            .then(data => {
                setResults(data.success ? (data.results || []) : [])
            })
            .catch(err => {
                if (err.name !== 'AbortError') {
                    console.error('Search failed:', err)
                    setError(err.message)
                    setResults([])
                }
            })
            .finally(() => {
                if (!controller.signal.aborted) setLoading(false)
            })

        return () => controller.abort()
    }, [query, lang])

    return (
        <>
            <SEOHead title={`${title} - AnimePulse`} description={text.description} />

            <section className="search-page-header">
                <div className="container">
                    <div className="search-kicker">{text.title}</div>
                    <h1 className="search-title">{query ? query : text.prompt}</h1>
                    <p className="search-description">{text.description}</p>
                </div>
            </section>

            <div className="container search-layout grid-layout grid-2-col">
                <section className="search-results-section">
                    {loading && (
                        <div className="search-status">
                            <span className="search-spinner" />
                            {text.loading}
                        </div>
                    )}

                    {!loading && error && (
                        <div className="search-empty">
                            <h2>{text.emptyTitle}</h2>
                            <p>{text.emptyBody}</p>
                        </div>
                    )}

                    {!loading && !error && query && results.length === 0 && (
                        <div className="search-empty">
                            <h2>{text.emptyTitle}</h2>
                            <p>{text.emptyBody}</p>
                        </div>
                    )}

                    {!loading && !query && (
                        <div className="search-empty">
                            <h2>{text.prompt}</h2>
                            <p>{text.description}</p>
                        </div>
                    )}

                    {!loading && results.length > 0 && (
                        <div className="articles-grid search-results-grid">
                            {results.map(article => (
                                <ArticleCard key={article.slug} article={article} />
                            ))}
                        </div>
                    )}
                </section>

                <Sidebar />
            </div>
        </>
    )
}

export default Search
