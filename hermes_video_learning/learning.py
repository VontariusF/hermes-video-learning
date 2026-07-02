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
    """Parse a WebVTT subtitle file into plain text.

    Handles both manual and auto-generated YouTube subtitles.
    Auto-gen VTT uses a rolling-window pattern where each cue repeats
    previous text. We extract the diff between consecutive cues to
    reconstruct the original spoken text.
    """
    raw_lines = []
    with open(vtt_path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("WEBVTT") or line.startswith("Kind:") or line.startswith("Language:"):
                continue
            if "-->" in line:
                continue
            if line.isdigit():
                continue
            # Strip VTT timestamp tags like <00:00:01.360> and <c> tags
            clean = re.sub(r"<[^>]+>", "", line)
            clean = clean.strip()
            if clean:
                raw_lines.append(clean)

    if not raw_lines:
        return ""

    # Detect auto-generated rolling pattern:
    # Each line starts with or contains the previous line's text.
    # Strategy: extract only the NEW text from each line.
    result_words = []
    prev_words = []

    for line in raw_lines:
        current_words = line.split()
        if not current_words:
            continue

        if not prev_words:
            # First line - take all words
            result_words.extend(current_words)
            prev_words = current_words
            continue

        # Check if this line is a rolling continuation (starts with prev_words or overlap)
        # Find how many words from the start of current match the end of prev
        overlap = 0
        min_len = min(len(prev_words), len(current_words))
        for i in range(min_len, 0, -1):
            if current_words[:i] == prev_words[-i:]:
                overlap = i
                break

        if overlap > 0 and overlap >= len(prev_words) * 0.3:
            # Rolling continuation: add only the new words
            new_words = current_words[overlap:]
            result_words.extend(new_words)
            prev_words = current_words
        elif overlap == 0 and len(current_words) > 3:
            # Completely new line (manual subtitles or topic change)
            result_words.extend(current_words)
            prev_words = current_words
        else:
            # Short line, might be continuation fragment
            result_words.extend(current_words)
            prev_words = current_words

    return " ".join(result_words) if result_words else ""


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
    """Split text into sentences. Handles both punctuated and unpunctuated speech."""
    if not text or not text.strip():
        return []
    # First pass: split on sentence-ending punctuation
    parts = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    parts = [part.strip() for part in parts if part.strip()]

    # Second pass: for very long segments (auto-gen captions often lack punctuation),
    # split on spoken transition words and phrase boundaries
    MAX_SENTENCE_LEN = 300
    result = []
    for part in parts:
        if len(part) <= MAX_SENTENCE_LEN:
            result.append(part)
            continue
        # Split long segments on common spoken-word boundaries
        # These are natural pause points in speech
        boundaries = r"(?:\s+)(?=(?:so\s|um\s|uh\s|now\s|okay\s|well\s|but\s|and\s+so\b|right\s+so\b|you\s+know\b|i\s+mean\b|the\s+thing\s+is\b|what\s+we\b|let\s+me\b))"
        sub_parts = re.split(boundaries, part)
        for sub in sub_parts:
            sub = sub.strip()
            if not sub:
                continue
            if len(sub) <= MAX_SENTENCE_LEN:
                result.append(sub)
            else:
                # Last resort: split on commas for extremely long segments
                comma_parts = re.split(r",\s+", sub)
                current = ""
                for cp in comma_parts:
                    if current and len(current) + len(cp) > MAX_SENTENCE_LEN:
                        result.append(current.strip())
                        current = cp
                    else:
                        current = f"{current} {cp}" if current else cp
                if current.strip():
                    result.append(current.strip())
    return result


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
    """Durable storage for artifacts and Hermes-compatible skill generation."""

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

    def skill_dir_path(self, topic_slug: str) -> Path:
        return self.skill_dir / topic_slug

    def skill_references_dir(self, topic_slug: str) -> Path:
        return self.skill_dir_path(topic_slug) / "references"

    def maybe_write_skill_stub(self, artifact: LearningArtifact, topic: TopicNode) -> Optional[Path]:
        """Generate or update a Hermes-compatible SKILL.md after 3+ learnings.

        Produces a proper SKILL.md with YAML frontmatter and the standard
        section order per Hermes authoring standards. Accumulates knowledge
        across multiple artifacts rather than being write-once.
        """
        repeated = topic.learned_count >= 3
        if not repeated:
            return None

        skill_file = self.skill_path(topic.slug)
        skill_file.parent.mkdir(parents=True, exist_ok=True)

        # Always copy the latest artifact as a reference doc
        refs_dir = self.skill_references_dir(topic.slug)
        refs_dir.mkdir(parents=True, exist_ok=True)
        ref_path = refs_dir / f"{_sanitize_id(artifact.video_id)}.md"
        ref_path.write_text(artifact.to_markdown())

        # Build or update the SKILL.md
        existing = ""
        if skill_file.exists():
            existing = skill_file.read_text()

        skill_md = self._build_skill_md(topic, artifact, existing)
        skill_file.write_text(skill_md)
        log.info("Updated skill: %s (learned_count=%d)", topic.slug, topic.learned_count)
        return skill_file

    def _build_skill_md(self, topic: TopicNode, latest: LearningArtifact, existing: str) -> str:
        """Build a Hermes-compatible SKILL.md from accumulated learnings."""
        import hashlib

        # Parse existing frontmatter if present
        has_frontmatter = existing.startswith("---")
        existing_body = existing
        if has_frontmatter:
            parts = existing.split("---", 2)
            if len(parts) >= 3:
                existing_body = parts[2].strip()

        # YAML frontmatter
        description = f"Accumulated learnings on {topic.name.lower()} from {topic.learned_count} sources"
        if len(description) > 60:
            description = description[:57] + "..."

        frontmatter = (
            "---\n"
            f"name: {topic.slug}\n"
            f'description: "{description}"\n'
            "version: 1.0.0\n"
            "metadata:\n"
            "  hermes:\n"
            f"    tags: [{topic.slug}, learning, accumulated]\n"
            f"    category: learning\n"
            "---\n\n"
        )

        # Build standard sections per Hermes authoring standards
        # Section: Title
        title_section = f"# {topic.name} Knowledge Base\n\n"

        # Section: When to Use
        when_to_use = (
            "## When to Use\n"
            f"Reference this skill when working on topics related to {topic.name.lower()}.\n"
            f"This knowledge was accumulated from {topic.learned_count} learning sessions.\n\n"
        )

        # Section: Summary (thesis + latest summary)
        thesis = topic.thesis or f"Reusable workflow notes for {topic.name}."
        summary_section = f"## Core Thesis\n{thesis}\n\n"

        # Section: Procedure / Key Knowledge (accumulated takeaways)
        procedure_lines = []
        # Try to extract accumulated takeaways from reference files
        refs_dir = self.skill_references_dir(topic.slug)
        if refs_dir.exists():
            ref_files = sorted(refs_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
            for ref_file in ref_files[:5]:  # Last 5 artifacts
                ref_content = ref_file.read_text()
                # Extract Key Takeaways section
                in_takeaways = False
                for line in ref_content.split("\n"):
                    if "## Key Takeaways" in line:
                        in_takeaways = True
                        continue
                    if in_takeaways and line.startswith("## "):
                        break
                    if in_takeaways and line.strip().startswith("- "):
                        procedure_lines.append(line.strip())
        # Dedupe while preserving order
        seen_takeaways = set()
        unique_takeaways = []
        for line in procedure_lines:
            if line not in seen_takeaways:
                seen_takeaways.add(line)
                unique_takeaways.append(line)

        procedure_section = "## Key Knowledge\n"
        if unique_takeaways:
            for takeaway in unique_takeaways[:20]:
                procedure_section += f"{takeaway}\n"
        else:
            procedure_section += "- Knowledge accumulated from multiple sources. See references/ for detailed artifacts.\n"
        procedure_section += "\n"

        # Section: Vocabulary
        vocab_lines = []
        if refs_dir.exists():
            for ref_file in sorted(refs_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]:
                ref_content = ref_file.read_text()
                in_vocab = False
                for line in ref_content.split("\n"):
                    if "## Vocabulary" in line:
                        in_vocab = True
                        continue
                    if in_vocab and line.startswith("## "):
                        break
                    if in_vocab and line.strip().startswith("- "):
                        word = line.strip("- ").strip()
                        if word not in vocab_lines:
                            vocab_lines.append(word)
        vocab_section = "## Domain Vocabulary\n"
        if vocab_lines:
            vocab_section += ", ".join(vocab_lines[:15]) + "\n\n"
        else:
            vocab_section += "See reference artifacts for domain-specific terminology.\n\n"

        # Section: Pitfalls
        pitfalls_section = (
            "## Pitfalls\n"
            "- Knowledge is extracted from transcripts/papers and may contain simplifications.\n"
            "- Cross-reference with primary sources for critical decisions.\n"
            "- Older artifacts may contain outdated information.\n\n"
        )

        # Section: Verification
        verification_section = (
            "## Verification\n"
            "- Review the references/ directory for full source artifacts.\n"
            f"- Each artifact includes source URL, transcript excerpt, and generation metadata.\n"
            f"- Last updated from: {latest.title}\n"
            f"- Source: {latest.source_url}\n\n"
        )

        # Section: References (progressive disclosure pointer)
        refs_section = (
            "## References\n"
            "Detailed learning artifacts are in the `references/` directory.\n"
            "Use `skill_view` with a specific reference path for deeper detail.\n"
        )

        return (
            frontmatter
            + title_section
            + when_to_use
            + summary_section
            + procedure_section
            + vocab_section
            + pitfalls_section
            + verification_section
            + refs_section
        )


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
