import React, { useState, useEffect, useRef } from 'react';
import './SidebarVideo.css';
import { useLang } from '../context/LanguageContext';
import { API_BASE } from '../config';
import { buildYouTubeEmbedUrl, getYouTubeId } from '../utils/youtubeEmbed';

function SidebarVideo() {
    const [trailers, setTrailers] = useState([]);
    const [currentIndex, setCurrentIndex] = useState(0);
    const [isFloating, setIsFloating] = useState(false);
    const [isExpanded, setIsExpanded] = useState(false);
    const [isDismissed, setIsDismissed] = useState(false);
    const [isPlaying, setIsPlaying] = useState(false);
    const containerRef = useRef(null);
    const iframeRef = useRef(null);
    const { t } = useLang();

    // Initialize from cache if possible
    useEffect(() => {
        try {
            const stored = sessionStorage.getItem('sidebar_trailers_cache');
            if (stored) {
                setTrailers(JSON.parse(stored));
            }
        } catch (e) {}
    }, []);

    const handleIframeLoad = () => {
        if (iframeRef.current && iframeRef.current.contentWindow) {
            try {
                iframeRef.current.contentWindow.postMessage(
                    JSON.stringify({ event: 'listening' }),
                    'https://www.youtube.com'
                );
            } catch (e) {
                // Ignore cross-origin errors if any
            }
        }
    };

    useEffect(() => {
        // Skip fetch if already loaded from cache
        if (trailers.length > 0) return;

        // Fetch trailers from the database
        fetch(`${API_BASE}/api/featured-videos`)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.trailers && data.trailers.length > 0) {
                    setTrailers(data.trailers);
                    try {
                        sessionStorage.setItem('sidebar_trailers_cache', JSON.stringify(data.trailers));
                    } catch (e) {}
                }
            })
            .catch(err => console.error('Error fetching trailers:', err));
    }, [trailers.length]);

    // IntersectionObserver to detect when to float
    useEffect(() => {
        if (isDismissed || trailers.length === 0) return;

        const observer = new IntersectionObserver(
            ([entry]) => {
                if (entry.boundingClientRect.top < 0 && !entry.isIntersecting) {
                    setIsFloating(true);
                } else {
                    setIsFloating(false);
                    setIsExpanded(false);
                }
            },
            { threshold: 0 }
        );

        if (containerRef.current) {
            observer.observe(containerRef.current);
        }

        return () => {
            if (containerRef.current) {
                observer.unobserve(containerRef.current);
            }
        };
    }, [isDismissed, trailers.length]);

    // Listen for YouTube postMessage to detect when the video ends (playerState === 0)
    useEffect(() => {
        if (trailers.length <= 1) return;
        
        const handleMessage = (event) => {
            if (event.origin !== "https://www.youtube.com") return;
            try {
                let data = event.data;
                if (typeof data === 'string') {
                    data = JSON.parse(data);
                }
                if (data && data.event === 'infoDelivery' && data.info && data.info.playerState === 0) {
                    setCurrentIndex((prev) => (prev + 1) % trailers.length);
                }
            } catch (e) {
                // ignore
            }
        };

        window.addEventListener('message', handleMessage);
        return () => window.removeEventListener('message', handleMessage);
    }, [trailers.length]);

    if (trailers.length === 0 || isDismissed) return null;

    const currentTrailer = trailers[currentIndex];
    
    const embedUrl = buildYouTubeEmbedUrl(currentTrailer.trailer_url, window.location.origin);

    // Extract video ID for thumbnail (avoids loading iframe until user clicks)
    const videoId = getYouTubeId(currentTrailer.trailer_url);
    const thumbnailUrl = videoId ? `https://i.ytimg.com/vi/${videoId}/mqdefault.jpg` : null;
    
    const handleNext = () => {
        setCurrentIndex((prev) => (prev + 1) % trailers.length);
        setIsPlaying(false);
    };

    return (
        <div className="sidebar-video-placeholder" ref={containerRef} style={{ minHeight: isFloating ? '280px' : 'auto' }}>
            <div className={isFloating ? `sidebar-video-floating ${isExpanded ? 'expanded' : ''}` : "sidebar-section sidebar-video-normal"}>
                
                <div className="floating-header" style={{ display: isFloating ? 'flex' : 'none' }}>
                    <span className="floating-title">{currentTrailer.title}</span>
                    <div className="floating-controls">
                        <button onClick={() => setIsExpanded(!isExpanded)} title={isExpanded ? t.sidebar.collapseTrailer : t.sidebar.expandTrailer}>
                            {isExpanded ? '\u2199' : '\u2922'}
                        </button>
                        <button onClick={() => setIsDismissed(true)} title={t.sidebar.closeTrailer}>✖</button>
                    </div>
                </div>

                <h3 className="sidebar-title" style={{ display: !isFloating ? 'flex' : 'none' }}>
                    <span className="title-icon">🎥</span>
                    {t.sidebar.trendingTrailers}
                </h3>

                <div className="sidebar-video-wrapper">
                    {/* Click-to-play: show thumbnail first, only mount iframe on click */}
                    {isPlaying ? (
                        <iframe 
                            ref={iframeRef}
                            onLoad={handleIframeLoad}
                            src={embedUrl}
                            title={currentTrailer.title}
                            frameBorder="0"
                            referrerPolicy="strict-origin-when-cross-origin"
                            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                            allowFullScreen
                        />
                    ) : (
                        <div 
                            className="video-thumbnail-placeholder"
                            onClick={() => setIsPlaying(true)}
                            style={{
                                position: 'absolute',
                                top: 0,
                                left: 0,
                                width: '100%',
                                height: '100%',
                                cursor: 'pointer',
                                borderRadius: '8px',
                                overflow: 'hidden',
                                background: '#000',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                            }}
                        >
                            {thumbnailUrl && (
                                <img 
                                    src={thumbnailUrl} 
                                    alt={currentTrailer.title}
                                    loading="lazy"
                                    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                                />
                            )}
                            <div style={{
                                position: 'absolute',
                                width: '56px', height: '56px',
                                background: 'rgba(255,0,0,0.9)',
                                borderRadius: '50%',
                                display: 'flex', alignItems: 'center', justifyContent: 'center',
                                boxShadow: '0 2px 12px rgba(0,0,0,0.5)',
                            }}>
                                <svg viewBox="0 0 24 24" fill="white" width="24" height="24">
                                    <path d="M8 5v14l11-7z"/>
                                </svg>
                            </div>
                        </div>
                    )}
                </div>

                <div className="sidebar-video-info" style={{ display: !isFloating ? 'flex' : 'none' }}>
                    <h4 title={currentTrailer.title}>{currentTrailer.title}</h4>
                    <button className="next-btn" onClick={handleNext}>{t.sidebar.next} ⏭</button>
                </div>

                <div className="floating-footer" style={{ display: (isFloating && isExpanded) ? 'flex' : 'none' }}>
                    <p>{currentTrailer.synopsis ? currentTrailer.synopsis.substring(0, 150) + '...' : ''}</p>
                    <button className="next-btn" onClick={handleNext}>{t.sidebar.nextTrailer} ⏭</button>
                </div>
            </div>
        </div>
    );
}

export default SidebarVideo;
