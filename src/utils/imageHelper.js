// A utility function to generate a deterministic placeholder image for an article
// This ensures that even if an image fails to load (due to hotlink protection),
// each article consistently displays a beautiful fallback image instead of everyone showing the exact same one.

export function getPlaceholderImage(slug) {
    if (!slug) return '/placeholders/0.jpg';
    
    // Simple hash function for the slug
    let hash = 0;
    for (let i = 0; i < slug.length; i++) {
        hash = slug.charCodeAt(i) + ((hash << 5) - hash);
    }
    
    // We have 4 placeholder images (0.jpg, 1.png, 2.png, 3.png)
    const index = Math.abs(hash) % 4;
    
    if (index === 0) return '/placeholders/0.jpg';
    return `/placeholders/${index}.png`;
}

export function getOptimizedImageSrc(src) {
    return src;
}

export function getOriginalImageSrc(src) {
    if (!src || typeof src !== 'string') return src;
    return src.replace(/(\.(?:png|jpe?g))\.webp$/i, '$1');
}

export function rewriteHtmlImagesToWebp(html) {
    return html;
}
