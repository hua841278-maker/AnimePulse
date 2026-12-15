import { useState, useEffect } from 'react'
import SEOHead from '../components/SEOHead'
import { useSearch } from '../context/SearchContext'
import { useLang } from '../context/LanguageContext'
import { API_BASE } from '../config'
import './Anime.css'



// Module-level cache — persists across navigations
let cachedAnimeList = null

export function getAnimeRobots(loading, animeList) {
    if (loading) return ''
    return animeList.length === 0 ? 'noindex, follow' : ''
}

function Anime() {
    const [animeList, setAnimeList] = useState(cachedAnimeList || [])
    const [loading, setLoading] = useState(!cachedAnimeList)
    const [selectedAnime, setSelectedAnime] = useState(null)
    const [activeFilter, setActiveFilter] = useState('ALL')
    const [activeGenre, setActiveGenre] = useState('ALL')
    const { searchQuery } = useSearch()
    const { t } = useLang()

    useEffect(() => {
        if (cachedAnimeList) return // Already cached, skip fetch
        fetch(`${API_BASE}/api/anime`)
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    cachedAnimeList = data.anime
                    setAnimeList(data.anime)
                }
            })
            .catch(err => console.error('Failed to fetch anime:', err))
            .finally(() => setLoading(false))
    }, [])

    const closeModal = () => setSelectedAnime(null)

    // Compute all unique genres from the current animeList
    const allGenres = Array.from(new Set(animeList.flatMap(anime => anime.genres || []))).sort()

    // Filter the anime list based on active filter, genre, and search query
    const filteredAnime = animeList.filter(anime => {
        let matchesType = true;
        if (activeFilter === 'AIRING') matchesType = anime.status === 'Currently Airing';
        else if (activeFilter === 'TV') matchesType = anime.type === 'TV';
        else if (activeFilter === 'MOVIE') matchesType = anime.type === 'Movie';

        let matchesGenre = true;
        if (activeGenre !== 'ALL') {
            matchesGenre = anime.genres && anime.genres.includes(activeGenre);
        }

        let matchesSearch = true;
        if (searchQuery.trim() !== '') {
            const query = searchQuery.trim().toLowerCase();
            const titleMatch = anime.title && anime.title.toLowerCase().includes(query);
            const titleEnglishMatch = anime.title_english && anime.title_english.toLowerCase().includes(query);
            const titleJapaneseMatch = anime.title_japanese && anime.title_japanese.toLowerCase().includes(query);

            matchesSearch = titleMatch || titleEnglishMatch || titleJapaneseMatch;
        }

        return matchesType && matchesGenre && matchesSearch;
    })

    // Compute Top Airing Anime for the sidebar (Top 10 sorted by score)
    const topAiring = [...animeList]
        .filter(anime => anime.status === 'Currently Airing')
        .sort((a, b) => b.score - a.score)
        .slice(0, 10);

    const getStatusLabel = (status) =>
        status === 'Currently Airing' ? t.anime.airing : status

    return (
        <>
            <SEOHead
                title={t.anime.seoTitle}
                description={t.anime.seoDesc}
                robots={getAnimeRobots(loading, animeList)}
            />

            <div className="container anime-page">
                <header className="anime-header">
                    <h1 className="anime-page-title">
                        <span className="title-icon">📺</span>
                        {t.anime.title}
                    </h1>
                    <p className="anime-page-desc">{t.anime.subtitle}</p>

                    <div className="anime-filters">
                        <button
                            className={`filter-btn ${activeFilter === 'ALL' ? 'active' : ''}`}
                            onClick={() => setActiveFilter('ALL')}
                        >{t.anime.filterAll}</button>
                        <button
                            className={`filter-btn ${activeFilter === 'AIRING' ? 'active' : ''}`}
                            onClick={() => setActiveFilter('AIRING')}
                        >{t.anime.filterAiring}</button>
                        <button
                            className={`filter-btn ${activeFilter === 'TV' ? 'active' : ''}`}
                            onClick={() => setActiveFilter('TV')}
                        >{t.anime.filterTV}</button>
                        <button
                            className={`filter-btn ${activeFilter === 'MOVIE' ? 'active' : ''}`}
                            onClick={() => setActiveFilter('MOVIE')}
                        >{t.anime.filterMovie}</button>
                    </div>

                    {allGenres.length > 0 && (
                        <div className="anime-genre-filters">
                            <button
                                className={`genre-chip ${activeGenre === 'ALL' ? 'active' : ''}`}
                                onClick={() => setActiveGenre('ALL')}
                            >{t.anime.genreAll}</button>
                            {allGenres.map(genre => (
                                <button
                                    key={genre}
                                    className={`genre-chip ${activeGenre === genre ? 'active' : ''}`}
                                    onClick={() => setActiveGenre(genre)}
                                >{genre}</button>
                            ))}
                        </div>
                    )}
                </header>

                <div className="anime-layout-wrapper">
                    {/* Main Content Area */}
                    <div className="anime-content">
                        {loading ? (
                            <div className="anime-loading">
                                <div className="loading-spinner"></div>
                                <p>{t.anime.loading}</p>
                            </div>
                        ) : filteredAnime.length === 0 ? (
                            <div className="anime-empty">
                                <p className="empty-icon">🔍</p>
                                <h3>{t.anime.emptyTitle}</h3>
                                <p>{t.anime.emptyDesc}</p>
                                <button className="reset-btn" onClick={() => { setActiveFilter('ALL'); setActiveGenre('ALL'); }}>{t.anime.resetFilter}</button>
                            </div>
                        ) : (
                            <div className="anime-grid">
                                {filteredAnime.map(anime => (
                                    <article
                                        key={anime.mal_id}
                                        className="anime-card card"
                                        onClick={() => setSelectedAnime(anime)}
                                    >
                                        <div className="anime-card-image">
                                            <img
                                                src={anime.cover_image}
                                                alt={anime.title}
                                                loading="lazy"
                                            />
                                            <div className="anime-card-overlay">
                                                <span className="anime-type-badge">{anime.type}</span>
                                                {anime.score > 0 && (
                                                    <span className="anime-score">⭐ {anime.score}</span>
                                                )}
                                            </div>
                                        </div>
                                        <div className="anime-card-body">
                                            <h3 className="anime-card-title">{anime.title}</h3>
                                            <div className="anime-card-meta">
                                                <span className="anime-status">{getStatusLabel(anime.status)}</span>
                                                {anime.episodes > 0 && (
                                                    <span className="anime-episodes">{anime.episodes} {t.anime.episodes}</span>
                                                )}
                                            </div>
                                            <div className="anime-genres">
                                                {(anime.genres || []).slice(0, 3).map(g => (
                                                    <span key={g} className="genre-tag">{g}</span>
                                                ))}
                                            </div>
                                            {anime.streaming_links && anime.streaming_links.length > 0 && (
                                                <div className="anime-streaming-count">
                                                    🔗 {anime.streaming_links.length} {t.anime.streamingCount}
                                                </div>
                                            )}
                                        </div>
                                    </article>
                                ))}
                            </div>
                        )}
                    </div>

                    {/* MAL-style Right Sidebar */}
                    <aside className="anime-sidebar">
                        <div className="sidebar-header">
                            <h3 className="sidebar-title">Top Airing Anime</h3>
                            <span className="sidebar-more">More</span>
                        </div>
                        <div className="ranking-list">
                            {topAiring.map((anime, index) => (
                                <article 
                                    key={anime.mal_id} 
                                    className="ranking-item"
                                    onClick={() => setSelectedAnime(anime)}
                                >
                                    <div className={`ranking-number rank-${index + 1}`}>{index + 1}</div>
                                    <img 
                                        src={anime.cover_image} 
                                        alt={anime.title} 
                                        className="ranking-cover" 
                                        loading="lazy" 
                                    />
                                    <div className="ranking-info">
                                        <h4 className="ranking-title">{anime.title}</h4>
                                        <div className="ranking-meta">
                                            <span className="ranking-type">{anime.type}{anime.episodes > 0 ? `, ${anime.episodes} eps` : ''}</span>
                                            <span className="ranking-score">⭐ {anime.score || 'N/A'}</span>
                                        </div>
                                    </div>
                                </article>
                            ))}
                        </div>
                    </aside>
                </div>
            </div>

            {/* Detail Modal */}
            {selectedAnime && (
                <div className="anime-modal-backdrop" onClick={closeModal}>
                    <div className="anime-modal" onClick={e => e.stopPropagation()}>
                        <button className="modal-close" onClick={closeModal}>✕</button>

                        <div className="modal-header">
                            <img
                                src={selectedAnime.cover_image}
                                alt={selectedAnime.title}
                                className="modal-cover"
                            />
                            <div className="modal-info">
                                <h2 className="modal-title">{selectedAnime.title}</h2>
                                <div className="modal-meta">
                                    {selectedAnime.score > 0 && <span className="modal-score">⭐ {selectedAnime.score}</span>}
                                    <span className="tag">{selectedAnime.type}</span>
                                    <span className="anime-status">{getStatusLabel(selectedAnime.status)}</span>
                                    {selectedAnime.episodes > 0 && <span>{selectedAnime.episodes} {t.anime.episodes}</span>}
                                </div>
                                <div className="modal-genres">
                                    {(selectedAnime.genres || []).map(g => (
                                        <span key={g} className="genre-tag">{g}</span>
                                    ))}
                                </div>
                            </div>
                        </div>

                        {selectedAnime.synopsis && (
                            <div className="modal-synopsis">
                                <h3>{t.anime.synopsis}</h3>
                                <p>{selectedAnime.synopsis}</p>
                            </div>
                        )}

                        {selectedAnime.trailer_url && (
                            <div className="modal-trailer">
                                <h3>{t.anime.trailer}</h3>
                                <div className="trailer-wrapper">
                                    <iframe
                                        src={selectedAnime.trailer_url}
                                        title="Trailer"
                                        allowFullScreen
                                    ></iframe>
                                </div>
                            </div>
                        )}

                        {selectedAnime.streaming_links && selectedAnime.streaming_links.length > 0 && (
                            <div className="modal-streaming">
                                <h3>{t.anime.streamingLinks}</h3>
                                <div className="streaming-links-grid">
                                    {selectedAnime.streaming_links.map((link, i) => (
                                        <a
                                            key={i}
                                            href={link.url}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="streaming-link-btn"
                                        >
                                            <span className="streaming-icon">▶</span>
                                            <span>{link.name}</span>
                                        </a>
                                    ))}
                                </div>
                            </div>
                        )}
                    </div>
                </div>
            )}
        </>
    )
}

export default Anime
