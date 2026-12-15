import { useState, useEffect } from 'react';
import { usePublicUser } from '../context/PublicUserContext';
import { useLang } from '../context/LanguageContext';
import { API_BASE } from '../config';
import './LikeButton.css';

function LikeButton({ slug }) {
    const { publicUser, getAuthHeader } = usePublicUser();
    const { t } = useLang();
    const [likes, setLikes] = useState(0);
    const [hasLiked, setHasLiked] = useState(false);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        const fetchLikes = async () => {
            try {
                let url = `${API_BASE}/api/articles/${slug}/likes`;
                if (publicUser?.id) {
                    url += `?user_id=${publicUser.id}`;
                }
                const res = await fetch(url);
                const data = await res.json();
                if (data.success) {
                    setLikes(data.likes);
                    setHasLiked(data.has_liked);
                }
            } catch (err) {
                console.error("Failed to fetch likes", err);
            } finally {
                setLoading(false);
            }
        };

        if (!slug) return undefined;

        if ('requestIdleCallback' in window) {
            const idleId = window.requestIdleCallback(fetchLikes, { timeout: 2000 });
            return () => window.cancelIdleCallback(idleId);
        }

        const timeoutId = window.setTimeout(fetchLikes, 1200);
        return () => window.clearTimeout(timeoutId);
    }, [slug, publicUser]);

    const toggleLike = async () => {
        if (!publicUser?.session_token) {
            alert(t.like.loginAlert);
            return;
        }

        try {
            // Optimistic UI update
            const newHasLiked = !hasLiked;
            setHasLiked(newHasLiked);
            setLikes(prev => newHasLiked ? prev + 1 : prev - 1);

            const res = await fetch(`${API_BASE}/api/articles/${slug}/like`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    ...getAuthHeader(),  // ← Bearer session_token
                },
                body: JSON.stringify({}),  // user_id comes from JWT on server
            });
            const data = await res.json();
            
            if (data.success) {
                setLikes(data.likes);
                setHasLiked(data.has_liked);
            }
        } catch (err) {
            console.error("Failed to toggle like", err);
            // Revert on error
            setHasLiked(!hasLiked);
            setLikes(prev => hasLiked ? prev + 1 : prev - 1);
        }
    };

    if (loading) return <button className="like-btn" disabled>♡ ...</button>;

    return (
        <button 
            className={`like-btn ${hasLiked ? 'liked' : ''}`} 
            onClick={toggleLike}
            title={publicUser ? t.like.like : t.like.loginHint}
        >
            <span className="like-icon">{hasLiked ? '❤️' : '🤍'}</span>
            <span className="like-count">{likes}</span>
        </button>
    );
}

export default LikeButton;
