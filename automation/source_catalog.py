"""Configured discovery seeds and server-created successful-body receipts, not content votes."""
import copy
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, urlunsplit, unquote
from bs4 import BeautifulSoup
from outbound_web import PublicWebClient
from editorial_runtime import consume


def _source(name, url, kind='media', enabled=True):
    return dict(name=name,url=url,kind=kind,enabled=enabled,
                host=urlsplit(url).hostname.removeprefix('www.'))


CATALOG = (
    _source('Aniplex','https://www.aniplex.co.jp/news/','official'),
    _source('Toei','https://www.toei-anim.co.jp/','official'),
    _source('V-STORAGE','https://v-storage.jp/','official'),
    _source('KADOKAWA','https://www.kadokawa-animation.jp/','official'),
    _source('Pony Canyon','https://news.ponycanyon.co.jp/anime','official',False),
    _source('Shochiku','https://www.shochiku.co.jp/cinema/anime/tv/','official'),
    _source('TV Tokyo','https://www.tv-tokyo.co.jp/anime/','official'),
    _source('NHK','https://www.nhk.jp/g/anime/','official'),
    _source('YTV','https://www.ytv.co.jp/anime/','official',False),
    _source('TBS','https://www.tbs.co.jp/anime/','official'),
    _source('Sunrise','https://www.sunrise-inc.co.jp/work/newslist.php','official'),
    _source('Anime!Anime!','https://animeanime.jp/'),
    _source('ORICON','https://www.oricon.co.jp/anime/'),
    _source('MANTANWEB','https://mantan-web.jp/'),
    _source('Dengeki','https://dengekionline.com/'),
    _source('Comic Natalie','https://natalie.mu/comic','media',False),
    _source('Animate Times','https://www.animatetimes.com/','media',False),
    _source('Anime Corner','https://animecorner.me/feed/'),
    _source('Anime Herald','https://www.animeherald.com/feed/'),
    _source('Anime UK News','https://animeuknews.net/feed/'),
    _source('Otaku USA','https://otakuusamagazine.com/feed/'),
    _source('MyAnimeList','https://myanimelist.net/rss/news.xml'),
    _source('HIDIVE','https://news.hidive.com/','official'),
    _source('Anime Feminist','https://www.animefeminist.com/feed/'),
    _source('Sakuga Blog','https://blog.sakugabooru.com/feed/'),
)
_identities = {s['host']:s['kind'] for s in CATALOG}
_identities.update({'cbr.com':'media','animenewsnetwork.com':'media',
                    'crunchyroll.com':'official','siliconera.com':'media','animegeek.com':'media'})


def identity(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ('http','https') or parts.username or parts.password:
            return None
        return _identities.get((parts.hostname or '').removeprefix('www.'))
    except (TypeError,ValueError):
        return None


class StoredCandidate(dict):
    """Created only at the private SQL read boundary; client JSON cannot mint it."""


class VerifiedSource(dict):
    """Runtime evidence of an actual successful public fetch, not an editorial verdict."""


def _hash(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical_source_url(url):
    """Dedup identity only: never replace fetched URLs or evidence equality."""
    parts = urlsplit(str(url))
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password:
        raise ValueError('invalid source URL')
    host = parts.hostname.lower()
    if ':' in host: host = '[' + host + ']'
    port = parts.port
    if port is not None and (parts.scheme, port) not in (('http', 80), ('https', 443)):
        host += ':' + str(port)
    query = []
    for pair in parts.query.split('&'):
        key = unquote(pair.split('=', 1)[0]).lower()
        if not key.startswith('utm_') and key not in ('fbclid', 'gclid'):
            query.append(pair)
    return urlunsplit((parts.scheme, host, parts.path, '&'.join(query), ''))


def discovery_hint(entry):
    """Only source-supplied signals; discovery time is deliberately excluded."""
    import json
    return _hash(json.dumps([str(entry.get(key) or '') for key in
                            ('title', 'text_content', 'date')], ensure_ascii=False))


def source_retry_eligible(candidate, now=None):
    """Server-owned retry state is enforced before all shared-processor IO."""
    if not isinstance(candidate, StoredCandidate): return True
    meta = candidate.get('operational_metadata') or {}
    refresh = bool(meta.get('refresh_pending'))
    if refresh:
        attempts = meta.get('refresh_attempts',0)
        if type(attempts) is not int or attempts >= 3: return False
        retry = meta.get('refresh_retry_at')
    else:
        attempts = meta.get('recovery_attempts',0)
        if meta.get('exhausted') or type(attempts) is not int or attempts >= 3: return False
        retry = meta.get('next_retry_at')
    if not retry: return True
    try:
        value = datetime.fromisoformat(retry.replace('Z','+00:00'))
        if value.tzinfo is None: return False
        return value <= (now or datetime.now(timezone.utc))
    except (TypeError,ValueError,AttributeError):
        return False


def valid_evidence(candidate):
    evidence = candidate.get('_verified_source')
    return (isinstance(evidence,VerifiedSource) and evidence.get('url')==candidate.get('link')
            and evidence.get('sha256')==_hash(str(candidate.get('text_content') or ''))
            and bool(candidate.get('text_content')))


def prepare_seed(candidate, client=None, *, refresh=False):
    """Read a real body once. Search is deliberately absent from this boundary."""
    result = StoredCandidate(copy.deepcopy(candidate)) if isinstance(candidate,StoredCandidate) else copy.deepcopy(candidate)
    if valid_evidence(result) and not refresh:
        return result
    metadata = copy.deepcopy(result.get('operational_metadata') or {}) if isinstance(candidate,StoredCandidate) else {}
    receipt = metadata.get('verified_fetch') or {}
    result['_source_previous_metadata'] = copy.deepcopy(metadata)
    result['_source_previous_hash'] = receipt.get('sha256')
    result['_source_discovery_hint'] = metadata.get('discovery_hint')
    text = str(result.get('text_content') or '')
    if (not refresh and not metadata.get('refresh_pending')
            and isinstance(candidate,StoredCandidate) and receipt.get('url')==result.get('link')
            and receipt.get('sha256')==_hash(text) and text
            and receipt.get('final_url') and receipt.get('body_read') is True):
        result['_verified_source'] = VerifiedSource(receipt)
        return result
    consume('tool')
    if client is None:
        from editorial_discovery import allowed_to_fetch
        if not allowed_to_fetch(result.get('link','')):
            raise ValueError('source permission unavailable or disallowed')
    document = (client or PublicWebClient()).fetch(result.get('link',''))
    text = document.get('text','').strip()
    if not text:
        raise ValueError('source body was not read')
    receipt = VerifiedSource(url=result['link'],final_url=document['final_url'],
        title=document.get('title') or result.get('title',''),sha256=_hash(text),body_read=True,
        source_kind=identity(document['final_url']),fetched_at=datetime.now(timezone.utc).isoformat())
    result['text_content'] = text
    result['html_content'] = document.get('html_excerpt','')
    result['_verified_source'] = receipt
    if metadata.get('verified_fetch', {}).get('sha256') != receipt['sha256']:
        for key in ('recovery_attempts','exhausted','next_retry_at','draft_slug','draft_source_hash',
                    'failure_kind','incomplete_research_observations'):
            metadata.pop(key, None)
    for key in ('refresh_pending','refresh_attempts','refresh_retry_at'):
        metadata.pop(key, None)
    result['operational_metadata'] = dict(metadata,verified_fetch=dict(receipt))
    if not result.get('cover_image'):
        soup = BeautifulSoup(result['html_content'],'html.parser')
        image = soup.find('img',src=True)
        if image: result['cover_image'] = urljoin(document['final_url'],image['src'])
    return result


def source_observation(candidate):
    if not valid_evidence(candidate):
        return None
    receipt = candidate['_verified_source']
    return {'action':'fetch_url','arguments':{'url':receipt['url']},
            'reason':'Program supplied a successfully read source body; search is optional.',
            'result':{'final_url':receipt['final_url'],'title':receipt.get('title',''),
                      'text':candidate['text_content'],'html_excerpt':candidate.get('html_content','')},
            'source_identity':receipt.get('source_kind') or 'unclassified'}


def entry_slug(url):
    stem = re.sub('[^a-z0-9-]','-',urlsplit(url).path.lower()).strip('-')[:140]
    return (stem or 'source')+'-'+hashlib.sha256(url.encode()).hexdigest()[:12]


def discover_entries(source, document):
    """Parse at most five new leads, never treat their summaries as verified bodies."""
    import feedparser
    parsed = feedparser.parse(document['body'])
    if parsed.entries:
        rows = []
        for entry in parsed.entries[:5]:
            url = entry.get('link','')
            if urlsplit(url).scheme not in ('http','https'): continue
            media = entry.get('media_thumbnail') or entry.get('media_content') or []
            rows.append({'title':entry.get('title','')[:255], 'link':url,
                         'date':str(entry.get('updated') or entry.get('published') or '')[:90],
                         'text_content':BeautifulSoup(entry.get('summary',''),'html.parser').get_text(' ',strip=True)[:2000],
                         'cover_image':media[0].get('url','') if media else ''})
        return rows
    soup = BeautifulSoup(document['body'],'html.parser')
    root = soup.find('main') or soup
    rows,seen = [],set()
    for a in root.select('a[href]'):
        url = urljoin(document['final_url'],a['href']).split('#')[0]
        title = a.get_text(' ',strip=True)
        if (url in seen or url==source['url'] or not title or len(title)<8
                or urlsplit(url).scheme not in ('http','https')
                or (urlsplit(url).hostname or '').removeprefix('www.') != source['host']): continue
        # Entry discovery only, not a content-quality judgment.
        if not any(x in url.lower() for x in ('news','article','detail','topics','info','/20')): continue
        seen.add(url)
        rows.append({'title':title[:255],'link':url,'date':'','text_content':'','cover_image':''})
        if len(rows)==5: break
    return rows
