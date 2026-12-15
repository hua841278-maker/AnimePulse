import { useState, useEffect } from 'react';
import { usePublicUser } from '../context/PublicUserContext';
import { useLang } from '../context/LanguageContext';
import { API_BASE } from '../config';
import LazyGoogleLogin from './LazyGoogleLogin';
import './Comments.css';

function Comments({ slug }) {
    const { publicUser, getAuthHeader, loginPublicUser } = usePublicUser();
    const { t } = useLang();
    const [comments, setComments] = useState([]);
    const [newComment, setNewComment] = useState('');
    const [loading, setLoading] = useState(true);
    const [submitting, setSubmitting] = useState(false);

    useEffect(() => {
        const fetchComments = async () => {
            try {
                const url = new URL(`${API_BASE}/api/articles/${slug}/comments`);
                if (publicUser?.id) {
                    url.searchParams.append('user_id', publicUser.id);
                }
                const res = await fetch(url.toString());
                const data = await res.json();
                if (data.success) setComments(data.comments);
            } catch (err) {
                console.error("Failed to fetch comments", err);
            } finally {
                setLoading(false);
            }
        };
        if (!slug) return undefined;

        if ('requestIdleCallback' in window) {
            const idleId = window.requestIdleCallback(fetchComments, { timeout: 2500 });
            return () => window.cancelIdleCallback(idleId);
        }

        const timeoutId = window.setTimeout(fetchComments, 1500);
        return () => window.clearTimeout(timeoutId);
    }, [slug, publicUser?.id]);

    const handleLike = async (commentId) => {
        if (!publicUser) {
            alert(t.comments.loginPrompt);
            return;
        }

        // Optimistic UI update
        const originalComments = [...comments];
        setComments(comments.map(c => {
            if (c.id === commentId) {
                return {
                    ...c,
                    likes: c.has_liked ? Math.max(0, (c.likes || 0) - 1) : (c.likes || 0) + 1,
                    has_liked: !c.has_liked
                };
            }
            return c;
        }));

        try {
            const res = await fetch(`${API_BASE}/api/comments/${commentId}/like`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    ...getAuthHeader(),
                }
            });
            const data = await res.json();
            if (!data.success) {
                // Revert if failed
                setComments(originalComments);
            } else {
                // Sync with server if needed
                setComments(currentComments => currentComments.map(c => {
                    if (c.id === commentId) {
                        return { ...c, likes: data.likes, has_liked: data.has_liked };
                    }
                    return c;
                }));
            }
        } catch (err) {
            console.error("Failed to toggle like", err);
            setComments(originalComments);
        }
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (!publicUser) { alert(t.comments.loginPrompt); return; }
        if (!newComment.trim()) return;
        if (newComment.trim().length > 2000) { alert('评论不能超过 2000 字'); return; }

        setSubmitting(true);
        try {
            const res = await fetch(`${API_BASE}/api/articles/${slug}/comments`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    ...getAuthHeader(),   // ← sends Bearer session_token
                },
                body: JSON.stringify({ content: newComment.trim() })  // no longer sending user_id
            });
            const data = await res.json();
            if (data.success) {
                setComments([data.comment, ...comments]);
                setNewComment('');
            } else {
                alert(t.comments.failAlert + (data.detail || data.message));
            }
        } catch (err) {
            console.error("Failed to post comment", err);
            alert(t.comments.failRetry);
        } finally {
            setSubmitting(false);
        }
    };

    if (loading) return (
        <div className="comments-section">
            <h3 className="comments-title">💬 <span className="skeleton-text" style={{width:'80px', display:'inline-block'}}></span></h3>
            {[1,2,3].map(i => (
                <div key={i} className="comment-item" style={{marginBottom:'16px'}}>
                    <div className="skeleton-avatar"></div>
                    <div className="comment-content-wrapper" style={{flex:1}}>
                        <div className="skeleton-text" style={{width:'120px', marginBottom:'8px'}}></div>
                        <div className="skeleton-text" style={{width:'100%', marginBottom:'6px'}}></div>
                        <div className="skeleton-text" style={{width:'75%'}}></div>
                    </div>
                </div>
            ))}
        </div>
    );

    return (
        <div className="comments-section">
            <h3 className="comments-title">
                {t.comments.title} <span className="comments-count">({comments.length})</span>
            </h3>

            {publicUser ? (
                <form className="comment-form" onSubmit={handleSubmit}>
                    <img src={publicUser.picture} alt={publicUser.name} className="comment-avatar" />
                    <div className="comment-input-wrapper">
                        <textarea
                            className="comment-input"
                            placeholder={t.comments.placeholder}
                            value={newComment}
                            onChange={(e) => setNewComment(e.target.value)}
                            rows="3"
                            maxLength={2000}
                        />
                        <div className="comment-footer">
                            <span className="char-count">{newComment.length}/2000</span>
                            <button
                                type="submit"
                                className="btn btn-primary btn-sm comment-submit"
                                disabled={submitting || !newComment.trim()}
                            >
                                {submitting ? t.comments.submitting : t.comments.submit}
                            </button>
                        </div>
                    </div>
                </form>
            ) : (
                <div className="comment-login-prompt pseudo-input">
                    <p>{t.comments.loginPrompt.replace('(top-right)', 'below')}</p>
                    <div className="inline-google-login">
                        <LazyGoogleLogin
                            onSuccess={async (res) => await loginPublicUser(res)}
                            onError={() => console.error('Login Failed')}
                            buttonLabel={t.nav?.login || 'Sign in with Google'}
                            loadingLabel="Loading Google..."
                            theme="filled_black"
                            type="standard"
                            size="large"
                            shape="pill"
                            text="signin"
                        />
                    </div>
                </div>
            )}

            <div className="comments-list">
                {comments.length > 0 ? (
                    comments.map(comment => (
                        <div key={comment.id} className="comment-item">
                            <img src={comment.user_picture || '/placeholder-anime.jpg'} alt={comment.user_name} className="comment-avatar" />
                            <div className="comment-content-wrapper">
                                <div className="comment-header">
                                    <span className="comment-author">{comment.user_name}</span>
                                    <span className="comment-date">{new Date(comment.created_at).toLocaleDateString()}</span>
                                </div>
                                <p className="comment-body">{comment.content}</p>
                                <div className="comment-actions">
                                    <button 
                                        className={`comment-like-btn ${comment.has_liked ? 'liked' : ''}`}
                                        onClick={() => handleLike(comment.id)}
                                        title={comment.has_liked ? "Unlike" : "Like"}
                                    >
                                        <svg viewBox="0 0 24 24" width="16" height="16" stroke="currentColor" strokeWidth="2" fill={comment.has_liked ? "currentColor" : "none"} strokeLinecap="round" strokeLinejoin="round" className="heart-icon">
                                            <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"></path>
                                        </svg>
                                        <span className="like-count">{comment.likes || 0}</span>
                                    </button>
                                </div>
                            </div>
                        </div>
                    ))
                ) : (
                    <div className="no-comments">{t.comments.empty}</div>
                )}
            </div>
        </div>
    );
}

export default Comments;
