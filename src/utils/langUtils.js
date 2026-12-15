/**
 * Safely extracts a translated field from an article based on the current language.
 * Resolves unavailable article languages to the article's real canonical language.
 *
 * @param {Object} article - The article object (must contain translations object)
 * @param {string} lang - The current language code (e.g., 'en', 'zh', 'ja', 'ko')
 * @param {string} field - The field to extract (e.g., 'title', 'excerpt', 'html_content')
 * @returns {string} The translated text or the default text
 */
import { getArticleLanguage } from './articleLanguages'

function readField(data, field) {
    const values = field === 'excerpt'
        ? [data?.excerpt, data?.metaDescription, data?.meta_description]
        : [data?.[field]]
    return values.find(value => typeof value === 'string' && value.trim()) || ''
}

export function getTranslatedField(article, lang, field) {
    const resolvedLang = getArticleLanguage(article, lang)
    if (!resolvedLang) return ''

    const translated = readField(article.translations?.[resolvedLang], field)
    if (resolvedLang === 'zh') {
        const base = readField(article, field)
        // Keep the canonical Chinese fields on full articles, as the server renderer does.
        return (article.content || article.html_content) ? (base || translated) : (translated || base)
    }

    return translated
}
