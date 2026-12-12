"""GitHub ingestion without `git clone`.

Primary path: Git Trees API (`/git/trees/{ref}?recursive=1`): one listing call for the whole repo,
then file bodies from raw.githubusercontent.com (not counted against the REST rate limit).
Fallback: breadth-first Contents API walk, used when the Trees API is unavailable.
Results are cached in memory for ANALYZE_CACHE_TTL_SECONDS (default 300).
"""

import asyncio
import os
import re
from collections import deque
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

import httpx

from .cache import TTLCache, env_seconds
from .models import GraphPayload
from .parser import build_graph, is_supported

API_ROOT = "https://api.github.com"
RAW_ROOT = "https://raw.githubusercontent.com"
NO_SOURCE_MESSAGE = "No supported source files found (.py, .ts, .js). Try the sample project."
SKIP_DIRS = {
    ".git", "node_modules", "vendor", "dist", "build", "__pycache__",
    ".venv", "venv", "env", ".next", "coverage", "site-packages", ".tox", ".mypy_cache",
}
SKIP_SUFFIXES = (".min.js", ".bundle.js")
MAX_FILE_BYTES = 200_000
MAX_FILES_LIMIT = 500  # V2: was 50 in V1
TOTAL_TIMEOUT_SECONDS = 10.0
# Churn needs one extra GitHub call per commit (the list endpoint carries no `files`), so it is
# deliberately small. Set CHURN_COMMITS=0 to turn churn off, or 30+ with a GITHUB_TOKEN.
CHURN_COMMITS = max(0, min(100, int(os.getenv("CHURN_COMMITS", "10") or "10")))
COMPARE_FILE_LIMIT = 300  # GitHub truncates a compare at 300 files; past that, do a full fetch
CACHE_TTL_SECONDS = env_seconds("ANALYZE_CACHE_TTL_SECONDS", 300)

_REPO_URL = re.compile(
    r"^(?:https?://)?(?:www\.)?github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:/(?:tree|blob)/(?P<refpath>[^?#]+?)|/[^?#]*)?/?(?:[?#].*)?$"
)
MAX_REF_SEGMENTS = 4  # branch names may contain "/": try "a", "a/b", ... up to this many segments

_cache: TTLCache[tuple[str, str, str], GraphPayload] = TTLCache(maxsize=32, ttl_seconds=CACHE_TTL_SECONDS)


class FetchError(Exception):
    """User-facing ingestion error (maps to HTTP 400)."""


class _TreesUnavailable(Exception):
    """Trees API could not be used; fall back to the Contents API."""


@dataclass(frozen=True)
class RepoRef:
    owner: str
    repo: str
    ref: Optional[str] = None  # first segment after /tree/ (a branch/tag); None = default branch
    ref_path: Optional[str] = None  # everything after /tree/ ("feature/x/src"), used to resolve slashed branches

    def ref_candidates(self) -> list[str]:
        if not self.ref_path:
            return []
        parts = [p for p in self.ref_path.split("/") if p]
        return ["/".join(parts[: i + 1]) for i in range(min(len(parts), MAX_REF_SEGMENTS))]


@dataclass(frozen=True)
class _FileEntry:
    path: str
    download_url: str


def parse_repo_ref(url: str) -> RepoRef:
    match = _REPO_URL.match(url.strip())
    if not match:
        raise FetchError("Invalid GitHub URL. Use the form https://github.com/<owner>/<repo>.")
    owner, repo, ref_path = match.group("owner"), match.group("repo"), match.group("refpath")
    segments = [owner, repo, *(ref_path.split("/") if ref_path else [])]
    if any(s in (".", "..") for s in segments):
        raise FetchError("Invalid GitHub URL. Use the form https://github.com/<owner>/<repo>.")
    ref = ref_path.split("/", 1)[0] if ref_path else None
    return RepoRef(owner, repo, ref, ref_path)


def parse_repo_url(url: str) -> tuple[str, str]:
    ref = parse_repo_ref(url)
    return ref.owner, ref.repo


def clear_cache() -> None:
    _cache.clear()


def _headers() -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "legacylens"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _raise_for_status(response: httpx.Response, owner: str, repo: str) -> None:
    if response.status_code == 200:
        return
    if response.status_code == 404:
        raise FetchError(f"Repository {owner}/{repo} was not found or is private. Only public repos are supported.")
    if response.status_code in (403, 429):
        raise FetchError("GitHub API rate limit reached. Try again later, set GITHUB_TOKEN, or use the sample project.")
    raise FetchError(f"GitHub returned an unexpected status ({response.status_code}). Try the sample project.")


def _wanted(path: str, max_depth: int) -> bool:
    parts = path.split("/")
    return (
        is_supported(path)
        and not path.lower().endswith(SKIP_SUFFIXES)
        and len(parts) - 1 <= max_depth
        and not any(part in SKIP_DIRS for part in parts[:-1])
    )


def _breadth_first(paths: list[str]) -> list[str]:
    return sorted(paths, key=lambda p: (p.count("/"), p))


async def _default_branch(client: httpx.AsyncClient, ref: RepoRef) -> Optional[str]:
    response = await client.get(f"{API_ROOT}/repos/{ref.owner}/{ref.repo}")
    _raise_for_status(response, ref.owner, ref.repo)
    try:
        data = response.json()
    except ValueError:
        return None
    branch = data.get("default_branch") if isinstance(data, dict) else None
    return branch if isinstance(branch, str) and branch else None


class _RefNotFound(Exception):
    """The Trees API returned 404 for an explicit branch/tag candidate."""


def _skipped_message(skipped: int, max_depth: int) -> str:
    return (
        f"No analyzable source files found: {skipped} .py/.ts/.js files were skipped because they are deeper than "
        f"{max_depth} directories, inside vendored/build folders, minified, or over {MAX_FILE_BYTES // 1000} KB. "
        "Try the sample project."
    )


async def _list_via_trees(
    client: httpx.AsyncClient, ref: RepoRef, branch: str, max_files: int, max_depth: int, explicit: bool
) -> tuple[list[_FileEntry], bool, bool, int]:
    """Return (entries, truncated_by_cap, listing_incomplete, supported_files_skipped)."""
    try:
        response = await client.get(
            f"{API_ROOT}/repos/{ref.owner}/{ref.repo}/git/trees/{quote(branch, safe='')}", params={"recursive": "1"}
        )
    except httpx.HTTPError as exc:
        raise _TreesUnavailable(str(exc)) from exc
    if response.status_code == 409:  # "Git Repository is empty."
        raise FetchError(NO_SOURCE_MESSAGE)
    if response.status_code in (403, 429):
        _raise_for_status(response, ref.owner, ref.repo)
    if response.status_code == 404 and explicit:
        raise _RefNotFound(branch)
    if response.status_code != 200:
        raise _TreesUnavailable(f"status {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise _TreesUnavailable("invalid JSON") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tree"), list):
        raise _TreesUnavailable("unexpected payload")

    paths: list[str] = []
    skipped = 0
    for item in data["tree"]:
        if not (isinstance(item, dict) and item.get("type") == "blob" and isinstance(item.get("path"), str)):
            continue
        path = item["path"]
        if not is_supported(path):
            continue
        try:
            size = int(item.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        if size <= MAX_FILE_BYTES and _wanted(path, max_depth):
            paths.append(path)
        else:
            skipped += 1
    ordered = _breadth_first(paths)
    entries = [
        _FileEntry(p, f"{RAW_ROOT}/{ref.owner}/{ref.repo}/{quote(branch, safe='/')}/{quote(p)}")
        for p in ordered[:max_files]
    ]
    return entries, len(ordered) > max_files, bool(data.get("truncated")), skipped


async def _list_via_contents(
    client: httpx.AsyncClient, ref: RepoRef, branch: Optional[str], max_files: int, max_depth: int
) -> tuple[list[_FileEntry], bool]:
    """Breadth-first Contents API walk. Stops once max_files + 1 are seen."""
    found: list[_FileEntry] = []
    queue: deque[tuple[str, int]] = deque([("", 0)])
    params = {"ref": branch} if branch else None
    while queue:
        directory, depth = queue.popleft()
        url = f"{API_ROOT}/repos/{ref.owner}/{ref.repo}/contents/{quote(directory)}".rstrip("/")
        response = await client.get(url, params=params)
        _raise_for_status(response, ref.owner, ref.repo)
        try:
            entries = response.json()
        except ValueError as exc:
            raise FetchError("GitHub returned an unexpected response. Try again or use the sample project.") from exc
        if not isinstance(entries, list):
            continue
        entries = [e for e in entries if isinstance(e, dict)]
        for entry in sorted(entries, key=lambda e: str(e.get("path", ""))):
            kind, path = entry.get("type"), entry.get("path", "")
            if kind == "dir":
                if entry.get("name") not in SKIP_DIRS and depth < max_depth:
                    queue.append((path, depth + 1))
            elif (
                kind == "file"
                and entry.get("download_url")
                and entry.get("size", 0) <= MAX_FILE_BYTES
                and _wanted(path, max_depth)
            ):
                found.append(_FileEntry(path, entry["download_url"]))
                if len(found) > max_files:
                    return found[:max_files], True
    return found, False


async def _download(client: httpx.AsyncClient, sem: asyncio.Semaphore, entry: _FileEntry) -> tuple[str, Optional[str]]:
    async with sem:
        try:
            response = await client.get(entry.download_url)
            if response.status_code == 200:
                return entry.path, response.text
        except httpx.HTTPError:
            pass
    return entry.path, None


async def _fetch(
    ref: RepoRef,
    max_files: int,
    max_depth: int,
    reuse: Optional[dict[str, str]] = None,
    changed: Optional[set[str]] = None,
) -> tuple[GraphPayload, dict[str, str]]:
    warnings: list[str] = []
    async with httpx.AsyncClient(headers=_headers(), timeout=8.0, follow_redirects=True) as client:
        candidates = ref.ref_candidates()
        explicit = bool(candidates)
        if not explicit:
            candidates = [await _default_branch(client, ref) or "HEAD"]
        ingestion = "git-trees"
        listing_incomplete = False
        skipped = 0
        branch: Optional[str] = None
        entries: list[_FileEntry] = []
        truncated = False
        try:
            # Branch names may contain "/": for /tree/feature/x/src try "feature", then "feature/x", ...
            for candidate in candidates:
                try:
                    entries, truncated, listing_incomplete, skipped = await _list_via_trees(
                        client, ref, candidate, max_files, max_depth, explicit
                    )
                except _RefNotFound:
                    continue
                branch = candidate
                break
            else:
                raise FetchError(f"Branch or tag '{ref.ref}' was not found in {ref.owner}/{ref.repo}.")
        except _TreesUnavailable:
            ingestion = "contents"
            branch = candidates[0] if candidates[0] != "HEAD" else None
            entries, truncated = await _list_via_contents(client, ref, branch, max_files, max_depth)
        if not entries:
            raise FetchError(_skipped_message(skipped, max_depth) if skipped else NO_SOURCE_MESSAGE)
        churn = await fetch_churn(client, ref.owner, ref.repo, CHURN_COMMITS)
        entry_paths = {e.path for e in entries}
        if reuse is not None and changed is not None:
            # Incremental: keep the unchanged files from the previous snapshot, download only changed ones.
            files = {p: text for p, text in reuse.items() if p in entry_paths and p not in changed}
            to_download = [e for e in entries if e.path in changed]
        else:
            files = {}
            to_download = entries
        sem = asyncio.Semaphore(10)
        results = await asyncio.gather(*(_download(client, sem, e) for e in to_download))
        downloaded = {path: text for path, text in results if text is not None}
        files.update(downloaded)
        if reuse is not None and changed is not None:
            warnings.append(
                f"Incremental analysis: reused {len(files) - len(downloaded)} unchanged files and read "
                f"{len(downloaded)} from GitHub."
            )
        failed_downloads = len(to_download) - len(downloaded)

    if not files:
        raise FetchError("Could not download any source files from GitHub. Try the sample project.")
    if failed_downloads:
        warnings.append(
            f"{failed_downloads} of {len(to_download)} changed files could not be downloaded and were skipped."
        )
    if listing_incomplete:
        warnings.append("GitHub returned a partial file listing for this very large repository.")

    nodes, edges, cycles = build_graph(files, churn)
    unparsable = [n for n in nodes if n.parse_error]
    if unparsable:
        example = unparsable[0]
        warnings.append(
            f"{len(unparsable)} file{'s' if len(unparsable) > 1 else ''} could not be parsed and show no symbols or imports "
            f"(e.g. {example.path}: {example.parse_error})."
        )
    notice = (
        f"Repository has more than {max_files} supported source files; analyzed the first {max_files} "
        f"found breadth-first (directory depth <= {max_depth})."
        if truncated
        else None
    )
    graph = GraphPayload(
        source_type="github",
        repo_name=f"{ref.owner}/{ref.repo}",
        truncated=truncated,
        truncation_notice=notice,
        nodes=nodes,
        edges=edges,
        cycles=cycles,
        ingestion=ingestion,  # type: ignore[arg-type]
        ref=branch,
        warnings=warnings,
    )
    return graph, files


async def resolve_commit(repo_url: str) -> str:
    """The commit SHA that HEAD (or the branch/tag in the URL) points at right now. One GitHub API call."""
    ref = parse_repo_ref(repo_url)
    target = ref.ref_path or "HEAD"
    try:
        async with httpx.AsyncClient(headers=_headers(), timeout=8.0, follow_redirects=True) as client:
            response = await client.get(f"{API_ROOT}/repos/{ref.owner}/{ref.repo}/commits/{quote(target, safe='/')}")
    except httpx.HTTPError as exc:
        raise FetchError("Could not reach GitHub. Check your connection or use the sample project.") from exc
    _raise_for_status(response, ref.owner, ref.repo)
    try:
        data = response.json()
    except ValueError as exc:
        raise FetchError("GitHub returned an unexpected response. Try again or use the sample project.") from exc
    sha = data.get("sha") if isinstance(data, dict) else None
    if not isinstance(sha, str) or not sha:
        raise FetchError("GitHub did not return a commit for this repository.")
    return sha


async def fetch_churn(
    client: httpx.AsyncClient, owner: str, repo: str, limit: int = CHURN_COMMITS
) -> dict[str, int]:
    """How many of the last `limit` commits touched each path (one API call per commit).

    The commits list endpoint does not include `files`, so the per-commit call is required. Failures
    are silently ignored: churn is enrichment, never a reason to fail an analysis.
    """
    if limit <= 0:
        return {}
    try:
        response = await client.get(f"{API_ROOT}/repos/{owner}/{repo}/commits", params={"per_page": limit})
        if response.status_code != 200:
            return {}
        commits = response.json()
    except (httpx.HTTPError, ValueError):
        return {}
    shas = [c.get("sha") for c in commits if isinstance(c, dict) and isinstance(c.get("sha"), str)][:limit]

    async def files_of(sha: str) -> list[str]:
        try:
            response = await client.get(f"{API_ROOT}/repos/{owner}/{repo}/commits/{sha}")
            if response.status_code != 200:
                return []
            data = response.json()
        except (httpx.HTTPError, ValueError):
            return []
        return [f["filename"] for f in data.get("files", []) if isinstance(f, dict) and isinstance(f.get("filename"), str)]

    counts: dict[str, int] = {}
    for names in await asyncio.gather(*(files_of(sha) for sha in shas)):
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return counts


async def pull_request_shas(repo_url: str, number: int) -> tuple[str, str, str]:
    """(base sha, head sha, title) for a pull request. One GitHub API call."""
    ref = parse_repo_ref(repo_url)
    try:
        async with httpx.AsyncClient(headers=_headers(), timeout=8.0, follow_redirects=True) as client:
            response = await client.get(f"{API_ROOT}/repos/{ref.owner}/{ref.repo}/pulls/{number}")
    except httpx.HTTPError as exc:
        raise FetchError("Could not reach GitHub. Check your connection.") from exc
    if response.status_code == 404:
        raise FetchError(f"Pull request #{number} was not found in {ref.owner}/{ref.repo}.")
    if response.status_code != 200:
        raise FetchError(f"GitHub refused the pull request request ({response.status_code}).")
    data = response.json()
    base = (data.get("base") or {}).get("sha")
    head = (data.get("head") or {}).get("sha")
    if not base or not head:
        raise FetchError("GitHub returned a pull request without commit SHAs.")
    return base, head, str(data.get("title") or f"PR #{number}")


async def changed_files(repo_url: str, base_sha: str, head_sha: str) -> Optional[tuple[set[str], set[str]]]:
    """(added or modified paths, removed paths) between two commits, or None when GitHub cannot say."""
    ref = parse_repo_ref(repo_url)
    try:
        async with httpx.AsyncClient(headers=_headers(), timeout=8.0, follow_redirects=True) as client:
            response = await client.get(f"{API_ROOT}/repos/{ref.owner}/{ref.repo}/compare/{base_sha}...{head_sha}")
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or len(files) >= COMPARE_FILE_LIMIT:
        return None  # no file list, or a truncated one: fall back to a full fetch
    changed: set[str] = set()
    removed: set[str] = set()
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("filename"), str):
            continue
        if item.get("status") == "removed":
            removed.add(item["filename"])
        else:
            changed.add(item["filename"])
    return changed, removed


async def fetch_github_graph_with_sources(
    repo_url: str,
    max_files: int = MAX_FILES_LIMIT,
    max_depth: int = 4,
    commit_sha: Optional[str] = None,
    reuse: Optional[dict[str, str]] = None,
    changed: Optional[set[str]] = None,
) -> tuple[GraphPayload, dict[str, str]]:
    """Analyze a repo and also return the source text of every analyzed file (saved for incremental runs)."""
    ref = parse_repo_ref(repo_url)
    if commit_sha:
        ref = RepoRef(ref.owner, ref.repo, None, commit_sha)
    key = (ref.owner.lower(), ref.repo.lower(), ref.ref_path or "")
    hit = _cache.get(key)
    if hit is not None:
        return hit.model_copy(deep=True, update={"cached": True}), {}
    try:
        return await asyncio.wait_for(
            _fetch(ref, max_files, max_depth, reuse=reuse, changed=changed), timeout=TOTAL_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError as exc:
        raise FetchError("GitHub fetch timed out. Try a smaller repo or use the sample project.") from exc
    except httpx.HTTPError as exc:
        raise FetchError("Could not reach GitHub. Check your connection or use the sample project.") from exc


async def fetch_github_graph(
    repo_url: str,
    max_files: int = MAX_FILES_LIMIT,
    max_depth: int = 4,
    commit_sha: Optional[str] = None,
    reuse: Optional[dict[str, str]] = None,
    changed: Optional[set[str]] = None,
) -> GraphPayload:
    """Analyze a public GitHub repo within a 10s budget; repeated calls within the TTL are served from memory.

    With `commit_sha`, the files are read at that exact commit, so a saved snapshot always matches the
    commit it is stored under.
    """
    graph, sources = await fetch_github_graph_with_sources(
        repo_url, max_files, max_depth, commit_sha=commit_sha, reuse=reuse, changed=changed
    )
    if sources:  # only a fresh fetch is worth caching; a cache hit already knows the graph
        ref = parse_repo_ref(repo_url)
        effective = commit_sha or ref.ref_path or ""
        _cache.set((ref.owner.lower(), ref.repo.lower(), effective), graph.model_copy(deep=True))
    return graph
