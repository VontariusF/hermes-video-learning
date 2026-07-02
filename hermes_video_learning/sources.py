"""Source adapters for YouTube, papers, and GitHub repositories."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import quote_plus
from urllib.request import urlopen, Request

from .models import VideoCandidate


def normalize_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    elif isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("line") or "").strip())
            else:
                parts.append(str(item).strip())
        text = "\n".join(part for part in parts if part)
    else:
        text = str(value)
    text = html.unescape(text)
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _candidate_base(
    *,
    source_type: str,
    source_id: str,
    title: str,
    url: str,
    channel: str,
    description: str = "",
    normalized_text: str = "",
    published_at: Optional[str] = None,
    duration_seconds: Optional[int] = None,
    views: Optional[int] = None,
    source_name: Optional[str] = None,
    source_warning: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> VideoCandidate:
    return VideoCandidate(
        video_id=source_id,
        title=title,
        url=url,
        channel=channel,
        source_type=source_type,
        source_id=source_id,
        published_at=published_at,
        duration_seconds=duration_seconds,
        views=views,
        description=description,
        source=source_type,
        transcript_preview=normalized_text[:1200],
        normalized_text=normalized_text,
        source_name=source_name or channel or title,
        source_warning=source_warning,
        metadata=dict(metadata or {}),
    )


def candidate_from_youtube(payload: Dict[str, Any]) -> VideoCandidate:
    text = normalize_text(
        payload.get("transcript")
        or payload.get("transcript_text")
        or payload.get("description")
        or payload.get("summary")
        or payload.get("content")
    )
    return _candidate_base(
        source_type="youtube",
        source_id=str(payload.get("video_id") or payload.get("id") or payload.get("source_id") or ""),
        title=payload.get("title") or payload.get("name") or "Untitled video",
        url=payload.get("url") or payload.get("watch_url") or "",
        channel=payload.get("channel") or payload.get("source_name") or "YouTube",
        description=payload.get("description") or "",
        normalized_text=text,
        published_at=payload.get("published_at"),
        duration_seconds=payload.get("duration_seconds") or payload.get("duration"),
        views=payload.get("views"),
        source_name=payload.get("channel") or payload.get("source_name") or "YouTube",
        metadata=payload,
    )


def candidate_from_paper(payload: Dict[str, Any]) -> VideoCandidate:
    text = normalize_text(
        payload.get("full_text")
        or payload.get("pdf_text")
        or payload.get("html_text")
        or payload.get("abstract")
        or payload.get("summary")
        or payload.get("description")
    )
    return _candidate_base(
        source_type="paper",
        source_id=str(payload.get("paper_id") or payload.get("id") or payload.get("source_id") or payload.get("doi") or ""),
        title=payload.get("title") or payload.get("name") or "Untitled paper",
        url=payload.get("url") or payload.get("pdf_url") or payload.get("source_url") or "",
        channel=payload.get("venue") or payload.get("author") or payload.get("source_name") or "Paper",
        description=payload.get("abstract") or payload.get("summary") or "",
        normalized_text=text,
        published_at=payload.get("published_at") or payload.get("date"),
        source_name=payload.get("venue") or payload.get("source_name") or payload.get("author") or "Paper",
        source_warning=payload.get("warning") or "",
        metadata=payload,
    )


def candidate_from_github(payload: Dict[str, Any]) -> VideoCandidate:
    text = normalize_text(
        payload.get("readme")
        or payload.get("docs")
        or payload.get("description")
        or payload.get("content")
        or payload.get("topics")
    )
    repo = payload.get("repo") or payload.get("full_name") or payload.get("name") or "repo"
    return _candidate_base(
        source_type="github",
        source_id=str(payload.get("repo_id") or payload.get("id") or payload.get("source_id") or repo),
        title=payload.get("title") or repo,
        url=payload.get("html_url") or payload.get("url") or payload.get("homepage") or "",
        channel=payload.get("owner") or payload.get("organization") or payload.get("source_name") or "GitHub",
        description=payload.get("description") or "",
        normalized_text=text,
        published_at=payload.get("published_at") or payload.get("updated_at"),
        views=payload.get("stars") or payload.get("watchers"),
        source_name=payload.get("full_name") or payload.get("source_name") or repo,
        source_warning=payload.get("warning") or "",
        metadata=payload,
    )


def extract_pdf_text(path: Path | str) -> str:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return ""
    try:
        reader = PdfReader(str(path))
    except Exception:
        return ""
    parts: List[str] = []
    for page in reader.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        if text:
            parts.append(text)
    return normalize_text(parts)


def extract_html_text(html_payload: str) -> str:
    return normalize_text(html_payload)


def github_repo_readme_url(full_name: str) -> str:
    return f"https://raw.githubusercontent.com/{full_name}/HEAD/README.md"


def fetch_github_readme(full_name: str) -> str:
    url = github_repo_readme_url(full_name)
    try:
        req = Request(url, headers={"User-Agent": "HermesLearningSystem"})
        with urlopen(req, timeout=20) as resp:
            return normalize_text(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return ""


def fetch_github_contents(full_name: str, path: str = "", token: Optional[str] = None) -> List[Dict[str, Any]]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "HermesLearningSystem"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    suffix = f"/contents/{path}" if path else "/contents"
    url = f"https://api.github.com/repos/{full_name}{suffix}"
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []
    if isinstance(payload, list):
        return payload
    return [payload]


def fetch_github_docs(full_name: str, token: Optional[str] = None) -> str:
    parts: List[str] = []
    for path in ("docs", "documentation"):
        for item in fetch_github_contents(full_name, path=path, token=token):
            if item.get("type") != "file":
                continue
            name = (item.get("name") or "").lower()
            if not name.endswith((".md", ".txt", ".rst")):
                continue
            download_url = item.get("download_url")
            if not download_url:
                continue
            try:
                req = Request(download_url, headers={"User-Agent": "HermesLearningSystem"})
                with urlopen(req, timeout=20) as resp:
                    parts.append(resp.read().decode("utf-8", errors="ignore"))
            except Exception:
                continue
    return normalize_text(parts)


def fetch_github_repo_payload(full_name: str, token: Optional[str] = None) -> Dict[str, Any]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "HermesLearningSystem"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/repos/{full_name}"
    req = Request(url, headers=headers)
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_github_candidate(full_name: str, token: Optional[str] = None) -> VideoCandidate:
    payload = fetch_github_repo_payload(full_name, token=token)
    readme = fetch_github_readme(full_name)
    docs = fetch_github_docs(full_name, token=token)
    payload.setdefault("repo", full_name)
    payload.setdefault("readme", readme)
    payload.setdefault("docs", docs)
    payload.setdefault("html_url", payload.get("html_url") or f"https://github.com/{full_name}")
    return candidate_from_github(payload)


def search_arxiv_candidates(query: str, max_results: int = 10) -> List[VideoCandidate]:
    api = f"http://export.arxiv.org/api/query?search_query=all:{quote_plus(query)}&start=0&max_results={max_results}"
    try:
        req = Request(api, headers={"User-Agent": "HermesLearningSystem"})
        with urlopen(req, timeout=20) as resp:
            feed = resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return []

    entries = re.split(r"<entry>", feed)[1:]
    results: List[VideoCandidate] = []
    for entry in entries:
        title = normalize_text(re.search(r"<title>(.*?)</title>", entry, re.S).group(1) if re.search(r"<title>(.*?)</title>", entry, re.S) else "Untitled paper")
        summary = normalize_text(re.search(r"<summary>(.*?)</summary>", entry, re.S).group(1) if re.search(r"<summary>(.*?)</summary>", entry, re.S) else "")
        link_match = re.search(r'<link rel="alternate" type="text/html" href="([^"]+)"', entry)
        pdf_match = re.search(r'<link title="pdf" href="([^"]+)"', entry)
        source_id_match = re.search(r"<id>(.*?)</id>", entry, re.S)
        authors = re.findall(r"<name>(.*?)</name>", entry, re.S)
        payload = {
            "paper_id": source_id_match.group(1) if source_id_match else title,
            "title": title,
            "abstract": summary,
            "url": link_match.group(1) if link_match else (pdf_match.group(1) if pdf_match else ""),
            "pdf_url": pdf_match.group(1) if pdf_match else "",
            "author": ", ".join(authors[:4]),
            "html_text": summary,
        }
        results.append(candidate_from_paper(payload))
    return results


def search_github_candidates(query: str, max_results: int = 10, token: Optional[str] = None) -> List[VideoCandidate]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "HermesLearningSystem"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"https://api.github.com/search/repositories?q={quote_plus(query)}&per_page={max_results}"
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []

    results: List[VideoCandidate] = []
    for item in payload.get("items", []):
        full_name = item.get("full_name") or item.get("name") or ""
        readme = fetch_github_readme(full_name) if full_name else ""
        docs = fetch_github_docs(full_name, token=token) if full_name else ""
        repo_payload = {
            "repo": full_name,
            "full_name": full_name,
            "description": item.get("description") or "",
            "html_url": item.get("html_url") or "",
            "owner": (item.get("owner") or {}).get("login", ""),
            "stars": item.get("stargazers_count"),
            "watchers": item.get("watchers_count"),
            "topics": item.get("topics") or [],
            "readme": readme,
            "docs": docs,
        }
        results.append(candidate_from_github(repo_payload))
    return results


def search_youtube_candidates(query: str, max_results: int = 10) -> List[VideoCandidate]:
    """Best-effort YouTube search using yt-dlp if available."""
    try:
        import yt_dlp  # type: ignore
    except Exception:
        return []

    try:
        ydl = yt_dlp.YoutubeDL({
            "quiet": True,
            "skip_download": True,
            "extract_flat": True,
            "nocheckcertificate": True,
        })
        payload = ydl.extract_info(f"ytsearch{max_results}:{query}", download=False)
    except Exception:
        return []

    results: List[VideoCandidate] = []
    for entry in (payload.get("entries") or []):
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id") or entry.get("url") or entry.get("display_id") or ""
        if not video_id:
            continue
        url = entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={video_id}"
        results.append(candidate_from_youtube({
            "video_id": video_id,
            "title": entry.get("title") or "Untitled video",
            "url": url,
            "channel": entry.get("uploader") or entry.get("channel") or entry.get("creator") or "YouTube",
            "description": entry.get("description") or "",
            "duration_seconds": entry.get("duration"),
            "views": entry.get("view_count"),
            "published_at": entry.get("upload_date") or entry.get("timestamp"),
            "transcript_text": entry.get("description") or "",
        }))
    return results


def discover_candidates_from_queries(
    *,
    youtube_payloads: Sequence[Dict[str, Any]] = (),
    paper_queries: Sequence[str] = (),
    github_queries: Sequence[str] = (),
    github_token: Optional[str] = None,
) -> List[VideoCandidate]:
    candidates: List[VideoCandidate] = []
    candidates.extend(candidate_from_youtube(payload) for payload in youtube_payloads)
    for query in paper_queries:
        candidates.extend(search_arxiv_candidates(query))
    for query in github_queries:
        candidates.extend(search_github_candidates(query, token=github_token))
    return candidates


def discover_candidates_automatically(
    registry,
    config,
    github_token: Optional[str] = None,
) -> List[VideoCandidate]:
    from .automation import build_queries, topic_query_terms

    active_topics = registry.active_topics()
    if not active_topics:
        return []
    youtube_queries = build_queries(active_topics, config.youtube_templates)
    paper_queries = build_queries(active_topics, config.paper_templates)
    github_queries = build_queries(active_topics, config.github_templates)
    candidates: List[VideoCandidate] = []
    for query in youtube_queries:
        candidates.extend(search_youtube_candidates(query, max_results=config.youtube_max_results))
    for query in paper_queries:
        candidates.extend(search_arxiv_candidates(query, max_results=config.paper_max_results))
    for query in github_queries:
        candidates.extend(search_github_candidates(query, max_results=config.github_max_results, token=github_token))
    return candidates


def github_readme_text_from_payload(payload: Dict[str, Any]) -> str:
    readme = payload.get("readme") or ""
    docs = payload.get("docs") or ""
    desc = payload.get("description") or ""
    topics = payload.get("topics") or []
    return normalize_text("\n\n".join(
        part for part in [str(readme), str(docs), str(desc), " ".join(topics) if isinstance(topics, list) else str(topics)] if part
    ))
