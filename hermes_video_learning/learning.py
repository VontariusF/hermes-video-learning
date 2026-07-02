"""Transcript ingestion and durable learning artifact generation."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path
from typing import List, Optional, Sequence

from .models import LearningArtifact, TopicNode, VideoCandidate, utc_now_iso

log = logging.getLogger(__name__)


def _sanitize_id(video_id: str) -> str:
    """Sanitize video_id for use in filenames (handles GitHub owner/repo)."""
    return re.sub(r"[^a-zA-Z0-9._-]", "_", video_id)


STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "you", "your", "have",
    "are", "was", "were", "been", "will", "can", "could", "would", "should",
    "into", "about", "what", "when", "where", "there", "their", "they", "them",
    "than", "then", "those", "these", "because", "after", "before", "over", "under",
    "through", "using", "use", "used", "also", "just", "more", "most", "much",
    "very", "not", "but", "has", "had", "did", "done", "its", "it's", "we", "our",
    "something", "anything", "yourself", "themselves", "everyone", "actually",
    "important", "different", "together", "without", "another", "already",
    "however", "although", "between", "looking", "getting", "going", "being",
    "having", "other", "some", "many", "such", "same", "here", "only", "even",
    "still", "back", "again", "away", "both", "want", "make", "like", "need",
}


def normalize_transcript(transcript: object) -> str:
    if transcript is None:
        return ""
    if isinstance(transcript, str):
        return transcript.strip()
    if isinstance(transcript, list):
        lines = []
        for item in transcript:
            if isinstance(item, dict):
                text = item.get("text") or item.get("line") or ""
                if text:
                    lines.append(str(text).strip())
            else:
                line = str(item).strip()
                if line:
                    lines.append(line)
        return "\n".join(lines)
    return str(transcript).strip()


def _vtt_to_text(vtt_path: str) -> str:
    """Parse a WebVTT subtitle file into plain text lines."""
    lines = []
    prev = None
    with open(vtt_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("WEBVTT") or line.startswith("Kind:") or line.startswith("Language:"):
                continue
            if "-->" in line:
                continue
            # Skip cue identifiers (digit-only lines immediately before timestamps)
            if line.isdigit():
                continue
            # Strip VTT timestamp tags like <00:00:01.360> and <c> tags
            clean = re.sub(r"<[^>]+>", "", line)
            clean = clean.strip()
            # Only dedupe consecutive duplicates
            if clean and clean != prev:
                lines.append(clean)
                prev = clean
    return "\n".join(lines) if lines else ""


def _fetch_subtitle_ytdlp(video_id: str) -> Optional[str]:
    """Fetch YouTube transcript via yt-dlp subtitles (uses cookies + bun to bypass bot detection)."""
    import subprocess
    import tempfile
    import os
    import glob

    cookies_path = os.getenv("YT_COOKIES_PATH", "yt_cookies.txt")
    bun_path = os.getenv("BUN_PATH", "bun")
    out_dir = tempfile.mkdtemp(prefix="yt_sub_")
    out_tmpl = os.path.join(out_dir, "%(id)s")

    # Resolve relative cookies path against likely locations
    if not os.path.isabs(cookies_path):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for candidate in (
            os.path.join(os.getcwd(), cookies_path),
            os.path.join(repo_root, cookies_path),
        ):
            if os.path.exists(candidate):
                cookies_path = candidate
                break

    try:
        result = subprocess.run(
            [
                "yt-dlp",
                "--cookies", cookies_path,
                "--js-runtimes", f"bun:{bun_path}",
                "--extractor-args", "youtube:player_client=tv",
                "--write-subs", "--write-auto-subs",
                "--sub-lang", "en",
                "--skip-download",
                "--sub-format", "vtt",
                "-o", out_tmpl,
                f"https://www.youtube.com/watch?v={video_id}",
            ],
            capture_output=True, text=True, timeout=120,
        )
        vtt_files = sorted(glob.glob(os.path.join(out_dir, "*.vtt")))
        if not vtt_files:
            log.warning("yt-dlp produced no subtitles for %s (stderr: %s)", video_id, result.stderr[-200:] if result.stderr else "empty")
            return None
        # Prefer .en. subtitle over auto-generated or other langs
        preferred = [f for f in vtt_files if ".en." in os.path.basename(f)]
        chosen = preferred[0] if preferred else vtt_files[0]
        text = _vtt_to_text(chosen)
        if text:
            log.info("Fetched transcript for %s: %d chars", video_id, len(text))
        else:
            log.warning("VTT parse produced empty text for %s", video_id)
        return text
    except subprocess.TimeoutExpired:
        log.warning("yt-dlp timed out for %s", video_id)
        return None
    except Exception as e:
        log.warning("yt-dlp failed for %s: %s", video_id, e)
        return None
    finally:
        import shutil
        shutil.rmtree(out_dir, ignore_errors=True)


def fetch_youtube_transcript_text(video_id: str, languages: Optional[Sequence[str]] = None) -> str | None:
    """Fetch YouTube transcript via yt-dlp subtitles.

    Uses cookies + bun JS runtime to bypass YouTube bot detection on cloud IPs.
    Downloads the VTT subtitle file and parses it to plain text.
    """
    return _fetch_subtitle_ytdlp(video_id)

def split_sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    return [part.strip() for part in parts if part.strip()]


def extract_key_takeaways(sentences: Sequence[str], limit: int = 5) -> List[str]:
    scored = []
    for idx, sentence in enumerate(sentences):
        score = 0.0
        lower = sentence.lower()
        if len(sentence) >= 80:
            score += 1.0
        if any(term in lower for term in ("should", "must", "important", "key", "value", "risk")):
            score += 1.5
        if any(ch.isdigit() for ch in sentence):
            score += 0.5
        score += max(0.0, 0.3 - (idx * 0.03))
        scored.append((score, sentence))
    scored.sort(key=lambda item: item[0], reverse=True)
    selected = []
    for _, sentence in scored:
        if sentence not in selected:
            selected.append(sentence)
        if len(selected) >= limit:
            break
    return selected


def extract_claims(sentences: Sequence[str], limit: int = 7) -> List[str]:
    claims = []
    claim_terms = (
        "because",
        "therefore",
        "suggests",
        "means",
        "implies",
        "is why",
        "evidence",
        "should",
        "must",
        "need to",
        "ought to",
    )
    for sentence in sentences:
        lower = sentence.lower()
        has_claim_term = any(term in lower for term in claim_terms)
        has_digit = any(ch.isdigit() for ch in sentence)
        # Only include if there's a causal/claim term, or a digit AND a claim term together
        if has_claim_term:
            claims.append(sentence)
        if len(claims) >= limit:
            break
    return claims


def extract_vocabulary(text: str, limit: int = 10) -> List[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z\-']+", text.lower())
    counts = Counter(word for word in words if len(word) >= 8 and word not in STOPWORDS)
    return [word for word, _ in counts.most_common(limit)]


def summarize_transcript(sentences: Sequence[str], candidate: VideoCandidate) -> str:
    if not sentences:
        return "No transcript was available, so the artifact is a planning placeholder."
    # Build topic terms from the candidate's matched topics
    topic_terms = set()
    # Common high-signal terms
    topic_terms.update(("framework", "strategy", "risk", "execution", "architecture"))
    # Pull from matched topic keywords by looking at title/description
    text_for_terms = f"{candidate.title} {candidate.description} {candidate.normalized_text}".lower()
    for word in re.findall(r"[a-z]{4,}", text_for_terms):
        topic_terms.add(word)
    scores = []
    for idx, sentence in enumerate(sentences):
        score = 0.0
        lower = sentence.lower()
        for term in topic_terms:
            if term in lower:
                score += 0.3
        if len(sentence) > 120:
            score += 0.5
        if idx < 3:
            score += 0.5
        if any(term in lower for term in ("because", "therefore", "however", "instead")):
            score += 0.5
        scores.append((score, sentence))
    scores.sort(key=lambda item: item[0], reverse=True)
    chosen = [sentence for _, sentence in scores[:3]]
    if candidate.matched_topics:
        topic_text = ", ".join(candidate.matched_topics)
        return f"This video most strongly maps to {topic_text}. " + " ".join(chosen)
    return " ".join(chosen)


class LearningStore:
    """Durable storage for artifacts and optional reusable skill/playbook notes."""

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.artifact_dir = self.root / "artifacts"
        self.skill_dir = self.root / "skills"
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self.skill_dir.mkdir(parents=True, exist_ok=True)

    def artifact_path(self, artifact: LearningArtifact) -> Path:
        slug = artifact.topic_slug
        safe_id = _sanitize_id(artifact.video_id)
        return self.artifact_dir / f"{safe_id}_{slug}.json"

    def markdown_path(self, artifact: LearningArtifact) -> Path:
        slug = artifact.topic_slug
        safe_id = _sanitize_id(artifact.video_id)
        return self.artifact_dir / f"{safe_id}_{slug}.md"

    def save(self, artifact: LearningArtifact) -> dict:
        payload = artifact.to_dict()
        json_path = self.artifact_path(artifact)
        md_path = self.markdown_path(artifact)
        json_path.write_text(json.dumps(payload, indent=2, sort_keys=True))
        md_path.write_text(artifact.to_markdown())
        return {"json": str(json_path), "markdown": str(md_path)}

    def skill_path(self, topic_slug: str) -> Path:
        return self.skill_dir / topic_slug / "SKILL.md"

    def maybe_write_skill_stub(self, artifact: LearningArtifact, topic: TopicNode) -> Optional[Path]:
        repeated = topic.learned_count >= 3
        if not repeated:
            return None
        path = self.skill_path(topic.slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(
                f"# {topic.name} Learning Playbook\n\n"
                f"## Why this exists\n{topic.thesis or 'Reusable workflow notes for repeated learning in this topic.'}\n\n"
                f"## Trigger\nGenerated after repeated learning sessions reached the promotion threshold.\n\n"
                f"## Current Evidence\n- {artifact.title}\n- {artifact.source_url}\n"
            )
        return path


class TranscriptLearner:
    """Build learning artifacts from approved videos and transcripts."""

    def __init__(self, store: LearningStore):
        self.store = store

    def learn(
        self,
        candidate: VideoCandidate,
        topic: TopicNode,
        transcript: object,
        extra_notes: Optional[Sequence[str]] = None,
    ) -> LearningArtifact:
        text = normalize_transcript(transcript)
        if len(text.strip()) < 50:
            raise ValueError("transcript_too_short: transcript is empty or under 50 characters")
        sentences = split_sentences(text)
        summary = summarize_transcript(sentences, candidate)
        takeaways = extract_key_takeaways(sentences)
        claims = extract_claims(sentences)
        vocab = extract_vocabulary(text)
        excerpt = sentences[:8]
        notes = list(extra_notes or [])
        if not notes:
            notes.append("Transcript approved for learning after Telegram review.")
        artifact = LearningArtifact(
            video_id=candidate.video_id,
            topic_slug=topic.slug,
            topic_name=topic.name,
            title=candidate.title,
            source_url=candidate.url,
            source_type=candidate.source_type,
            source_id=candidate.source_key,
            source_name=candidate.source_name,
            summary=summary,
            key_takeaways=takeaways,
            claims=claims,
            vocabulary=vocab,
            notes=notes,
            transcript_excerpt=excerpt,
            metadata={
                "channel": candidate.channel,
                "published_at": candidate.published_at,
                "score": candidate.score,
                "source_type": candidate.source_type,
                "generated_at": utc_now_iso(),
            },
        )
        self.store.save(artifact)
        return artifact
