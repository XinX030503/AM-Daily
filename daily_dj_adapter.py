"""Apple Music web adapter for an independently authorized personal account."""

import base64
import json
import logging
import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Self
from urllib.parse import quote, urljoin, urlparse

import httpx

from daily_dj import (
    AppleAuthExpiredError,
    AppleMusicError,
    AppleWriteError,
    CatalogSong,
    ConfigError,
    LibraryTrack,
    ListeningProfile,
    ProfileItem,
    RecentLibraryAdd,
    clean_single_line,
    extract_catalog_id,
    parse_catalog_song,
    parse_library_track,
    parse_recently_added,
    redact,
    register_secret,
    summarize_music_items,
)

logger = logging.getLogger(__name__)

AMP_API_BASE = "https://amp-api.music.apple.com"
APPLE_WEB_BASE = "https://music.apple.com"
APPLE_ORIGIN = "https://music.apple.com"
APPLE_REFERER = "https://music.apple.com/"
APPLE_BROWSE_URL = f"{APPLE_WEB_BASE}/us/browse"

PLAYLIST_BATCH_SIZE = 50
SEARCH_RESULT_LIMIT = 5

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Apple 前端 JS 里的 ES256 JWT：既可能是 eyJhbGciOiJFUzI1Ni...（alg 在前的紧凑头），
# 也可能是 eyJ0eXAiOiJKV1QiLCJhbGciOiJFUzI1Ni...（typ 在前的真实线上格式）。
# 因此先按通用 JWT 形态提取，再解码 header 校验 alg == ES256 并用曲库接口探测可用性。
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
SCRIPT_SRC_RE = re.compile(
    r"""<script\b[^>]*?\bsrc=["']([^"']+\.js(?:\?[^"']*)?)["']""", re.IGNORECASE
)
ANY_JS_URL_RE = re.compile(r"""["']([^"']+\.js(?:\?[^"']*)?)["']""", re.IGNORECASE)


STOREFRONT_SEARCH_LANGUAGES = {
    "jp": "ja-JP",
    "cn": "zh-Hans-CN",
    "tw": "zh-Hant-TW",
    "hk": "zh-Hant-HK",
    "kr": "ko-KR",
}


class AppleMusicClient:
    def __init__(
        self,
        *,
        user_token: str,
        storefront: str = "jp",
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._user_token = user_token
        self._storefront = storefront.lower()
        self._sleep = sleep
        self._dev_token: str | None = None
        register_secret(user_token)
        self._http = httpx.Client(
            timeout=httpx.Timeout(30.0, connect=15.0),
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": USER_AGENT},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    @property
    def storefront(self) -> str:
        return self._storefront

    # ---------- 开发者 Token ----------

    @staticmethod
    def _jwt_part(token: str, index: int) -> dict[str, Any] | None:
        try:
            part_b64 = token.split(".")[index]
            padded = part_b64 + "=" * (-len(part_b64) % 4)
            decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
            return decoded if isinstance(decoded, dict) else None
        except (ValueError, TypeError, AttributeError, IndexError):
            return None

    @staticmethod
    def _jwt_alg(token: str) -> str | None:
        header = AppleMusicClient._jwt_part(token, 0)
        alg = header.get("alg") if header else None
        return str(alg) if alg else None

    @classmethod
    def _extract_dev_token_candidates(cls, text: str) -> list[str]:
        """提取 JS 中所有 header.alg=ES256 的 JWT，并让最可能是 amp-api 开发者 Token 的排前面。"""
        candidates: list[str] = []
        seen: set[str] = set()
        for match in JWT_RE.findall(text):
            if match in seen or cls._jwt_alg(match) != "ES256":
                continue
            seen.add(match)
            candidates.append(match)

        def rank(token: str) -> int:
            payload = cls._jwt_part(token, 1) or {}
            origin = payload.get("origin")
            # 形如 origin: "*.apple.com" 的通常是网页内嵌的其它用途 Token，amp-api 不接受
            if isinstance(origin, str) and "*" in origin:
                return 2
            # 标准 amp-api / MusicKit Token 带 root_https_origin，优先用它们探测
            if "root_https_origin" in payload:
                return 0
            return 1

        return sorted(candidates, key=rank)

    @staticmethod
    def _extract_script_urls(html: str, page_url: str) -> list[str]:
        html = html.replace("&amp;", "&")
        urls = [u.strip() for u in SCRIPT_SRC_RE.findall(html) if u.strip()]
        if not urls:
            urls = [
                u.strip()
                for u in ANY_JS_URL_RE.findall(html)
                if u.strip().startswith(("/", "http://", "https://", "./", "../"))
            ]
        resolved: list[str] = []
        seen: set[str] = set()
        for raw in urls:
            absolute = urljoin(page_url, raw)
            if absolute not in seen:
                seen.add(absolute)
                resolved.append(absolute)

        # 主入口 index-*.js 优先，其次 assets 目录，再其次其余脚本
        def priority(url: str) -> tuple[int, int]:
            path = urlparse(url).path
            if re.search(r"/assets/index[^/]*\.js$", path):
                return (0, 0)
            if "/assets/" in path:
                return (1, 0)
            return (2, 0)

        return sorted(resolved, key=priority)

    def _get_public_page(self, url: str, headers: Mapping[str, str]) -> httpx.Response:
        """Follow only HTTPS redirects to Apple hosts for public pages and assets."""
        for _ in range(6):
            parsed = urlparse(url)
            host = parsed.hostname or ""
            if (
                parsed.scheme != "https"
                or not (host == "apple.com" or host.endswith(".apple.com"))
                or parsed.username is not None
                or parsed.password is not None
            ):
                raise AppleMusicError("Apple Music 公共资源跳转到非 Apple HTTPS 地址")
            response = self._http.get(url, headers=headers)
            if not response.is_redirect or "location" not in response.headers:
                return response
            url = urljoin(url, response.headers["location"])
        raise AppleMusicError("Apple Music 公共资源跳转次数超过上限")

    def _fetch_dev_token_from_web(self) -> str:
        web_headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": APPLE_ORIGIN,
            "Referer": APPLE_REFERER,
        }
        try:
            browse_resp = self._get_public_page(APPLE_BROWSE_URL, web_headers)
        except httpx.RequestError as exc:
            raise AppleMusicError(
                f"无法访问 Apple Music 网页以获取开发者 Token（{type(exc).__name__}）"
            ) from None
        if browse_resp.status_code != 200:
            raise AppleMusicError(
                f"无法获取 Apple Music 网页（HTTP {browse_resp.status_code}），因此拿不到开发者 Token"
            )

        script_urls = self._extract_script_urls(browse_resp.text, str(browse_resp.url))
        if not script_urls:
            raise AppleMusicError(
                "Apple Music 网页中未找到前端主 JS 文件，无法提取开发者 Token"
            )

        tried: set[str] = set()
        for script_url in script_urls[:6]:
            script_host = urlparse(script_url).hostname or ""
            if urlparse(script_url).scheme != "https" or not (
                script_host == "apple.com" or script_host.endswith(".apple.com")
            ):
                continue
            try:
                js_resp = self._get_public_page(
                    script_url,
                    {
                        "User-Agent": USER_AGENT,
                        "Accept": "*/*",
                        "Origin": APPLE_ORIGIN,
                        "Referer": APPLE_REFERER,
                    },
                )
            except httpx.RequestError:
                continue
            if js_resp.status_code != 200:
                continue
            for token in self._extract_dev_token_candidates(js_resp.text):
                if token in tried:
                    continue
                tried.add(token)
                if self._probe_dev_token(token):
                    return token

        raise AppleMusicError(
            "未能从 Apple Music 前端 JS 中提取可用的开发者 Token，请稍后重试"
        )

    def _probe_dev_token(self, token: str) -> bool:
        """用一次只读曲库搜索确认 Token 能被 amp-api 接受（脚本里可能混有其它用途的 JWT）。"""
        url = f"{AMP_API_BASE}/v1/catalog/{quote(self._storefront, safe='')}/search"
        headers = {
            "Authorization": f"Bearer {token}",
            "Origin": APPLE_ORIGIN,
            "Referer": APPLE_REFERER,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        try:
            resp = self._http.get(
                url,
                params={"term": "love", "types": "songs", "limit": 1},
                headers=headers,
            )
        except httpx.RequestError as exc:
            raise AppleMusicError(
                f"验证 Apple Music 开发者 Token 时网络请求失败（{type(exc).__name__}）"
            ) from None
        return 200 <= resp.status_code < 300

    def _get_dev_token(self) -> str:
        if not self._dev_token:
            token = self._fetch_dev_token_from_web()
            register_secret(token)
            self._dev_token = token
        return self._dev_token

    # ---------- HTTP 基础 ----------

    def _headers(self, *, with_user_token: bool) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._get_dev_token()}",
            "Origin": APPLE_ORIGIN,
            "Referer": APPLE_REFERER,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if with_user_token:
            headers["Media-User-Token"] = self._user_token
        return headers

    @staticmethod
    def _json(resp: httpx.Response) -> dict[str, Any]:
        try:
            payload = resp.json()
        except ValueError:
            raise AppleMusicError(
                "Apple Music API 返回了无法解析的 JSON 响应"
            ) from None
        if not isinstance(payload, dict):
            raise AppleMusicError("Apple Music API 返回了意外的 JSON 结构")
        return payload

    @staticmethod
    def _retry_after_seconds(resp: httpx.Response) -> float | None:
        raw = resp.headers.get("retry-after")
        if not raw:
            return None
        try:
            value = float(raw.strip())
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        return max(1.0, min(value, 10.0))

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        with_user_token: bool = True,
        allow_404: bool = False,
        max_attempts: int = 3,
    ) -> httpx.Response:
        url = urljoin(AMP_API_BASE + "/", path)
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "amp-api.music.apple.com"
            or not parsed.path.startswith("/v1/")
        ):
            raise AppleMusicError(
                "拒绝向非 amp-api.music.apple.com 的地址发送 Apple Music 凭证"
            )

        is_write = method in {"POST", "PUT", "PATCH", "DELETE"}
        # Rotation owns the persistence, readback and replay policy for writes.
        max_attempts = 1 if is_write else max(1, max_attempts)
        headers = self._headers(with_user_token=with_user_token)
        for attempt in range(max_attempts):
            try:
                resp = self._http.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            except httpx.RequestError as exc:
                if attempt < max_attempts - 1:
                    delay = 2.0**attempt
                    logger.warning(
                        "Apple Music 网络请求失败（%s），%.0f 秒后重试",
                        type(exc).__name__,
                        delay,
                    )
                    self._sleep(delay)
                    continue
                message = (
                    f"连接 Apple Music API 失败（{type(exc).__name__}），请稍后重试"
                )
                if is_write:
                    # 连接未建立（ConnectError/ConnectTimeout）可确认请求未发出；
                    # 其余读超时/协议中断等无法确认服务端是否已执行。
                    may_have_written = not isinstance(
                        exc, (httpx.ConnectError, httpx.ConnectTimeout)
                    )
                    raise AppleWriteError(
                        message, may_have_written=may_have_written
                    ) from None
                raise AppleMusicError(message) from None

            if resp.status_code == 401:
                raise AppleAuthExpiredError(
                    "Apple Music 拒绝授权（HTTP 401）。请重新获取网页的 "
                    "media-user-token 并更新 APPLE_USER_TOKEN，再试跑。"
                )
            if resp.status_code == 404 and allow_404:
                return resp
            if 200 <= resp.status_code < 300:
                return resp

            if (
                resp.status_code == 429 or resp.status_code >= 500
            ) and attempt < max_attempts - 1:
                delay = self._retry_after_seconds(resp) or float(2**attempt)
                logger.warning(
                    "Apple Music API 返回 HTTP %s，%.1f 秒后重试（%s/%s）",
                    resp.status_code,
                    delay,
                    attempt + 1,
                    max_attempts - 1,
                )
                self._sleep(delay)
                continue

            # Do not expose response bodies, headers, query values or personal IDs.
            message = f"Apple Music API 请求失败（HTTP {resp.status_code}，{method}）"
            if is_write:
                # 5xx / 408 / 409 / 425 / 429 服务端可能已处理或状态不明；其余 4xx 明确拒绝、未写入。
                may_have_written = (
                    not 400 <= resp.status_code < 500
                    or resp.status_code
                    in {
                        408,
                        409,
                        425,
                        429,
                    }
                )
                raise AppleWriteError(
                    message,
                    may_have_written=may_have_written,
                    status_code=resp.status_code,
                )
            raise AppleMusicError(message)

        raise AppleMusicError(
            "Apple Music API 请求失败（重试次数已用尽）"
        )  # pragma: no cover

    # ---------- 用户听歌数据 ----------

    def _get_data(self, path: str, *, params: Mapping[str, Any]) -> list[Any]:
        resp = self._request(
            "GET", path, params=params, with_user_token=True, allow_404=True
        )
        if resp.status_code == 404:
            return []
        payload = self._json(resp)
        data = payload.get("data")
        if not isinstance(data, list):
            raise AppleMusicError("读取听歌记录失败：响应缺少 data 数组")
        return data

    def get_recent_played(self, limit: int = 30) -> list[ProfileItem]:
        data = self._get_data("/v1/me/recent/played/tracks", params={"limit": limit})
        return summarize_music_items(data)

    def get_heavy_rotation(self, limit: int = 10) -> list[ProfileItem]:
        data = self._get_data("/v1/me/history/heavy-rotation", params={"limit": limit})
        return summarize_music_items(data)

    def get_listening_profile(self) -> ListeningProfile:
        recent = self.get_recent_played(limit=30)
        heavy = self.get_heavy_rotation(limit=10)
        logger.info("听歌画像：最近播放 %s 条，近期常听 %s 条", len(recent), len(heavy))
        return ListeningProfile(recent=recent, heavy=heavy)

    # ---------- 曲库搜索 ----------

    def search_song(self, title: str, artist: str) -> list[CatalogSong]:
        term = clean_single_line(f"{title} {artist}")
        params: dict[str, Any] = {
            "term": term,
            "types": "songs",
            "limit": SEARCH_RESULT_LIMIT,
        }
        if language := STOREFRONT_SEARCH_LANGUAGES.get(self._storefront):
            params["l"] = language
        path = f"/v1/catalog/{quote(self._storefront, safe='')}/search"
        resp = self._request("GET", path, params=params, with_user_token=False)
        payload = self._json(resp)
        results = payload.get("results")
        if not isinstance(results, dict):
            return []
        songs_block = results.get("songs")
        if not isinstance(songs_block, dict):
            return []
        data = songs_block.get("data")
        if not isinstance(data, list):
            return []
        songs: list[CatalogSong] = []
        for item in data:
            if isinstance(item, Mapping):
                parsed = parse_catalog_song(item)
                if parsed:
                    songs.append(parsed)
        return songs

    def search_artists(self, artist: str, limit: int = 1) -> list[str]:
        """按艺人名搜索日区曲库，返回最匹配的官方艺人名（用于跨文字别名回退）。"""
        term = clean_single_line(artist)
        if not term:
            return []
        params: dict[str, Any] = {"term": term, "types": "artists", "limit": limit}
        if language := STOREFRONT_SEARCH_LANGUAGES.get(self._storefront):
            params["l"] = language
        path = f"/v1/catalog/{quote(self._storefront, safe='')}/search"
        resp = self._request("GET", path, params=params, with_user_token=False)
        payload = self._json(resp)
        results = payload.get("results")
        if not isinstance(results, dict):
            return []
        artists_block = results.get("artists")
        if not isinstance(artists_block, dict):
            return []
        data = artists_block.get("data")
        if not isinstance(data, list):
            return []
        names: list[str] = []
        for item in data:
            if not isinstance(item, Mapping):
                continue
            attrs = (
                item.get("attributes")
                if isinstance(item.get("attributes"), Mapping)
                else {}
            )
            name = clean_single_line(attrs.get("name"))
            if name:
                names.append(name)
        return names

    # ---------- 用户反馈 / 资料库新增（新增只读接口，调用方独立容错） ----------

    def get_song_ratings(self, catalog_ids: Sequence[str]) -> dict[str, int]:
        """批量查询用户对歌曲的星标/减少推荐评分；404 视为该批次暂无评分。"""
        ids = list(dict.fromkeys(str(cid) for cid in catalog_ids if cid))
        if not ids:
            return {}
        resp = self._request(
            "GET",
            "/v1/me/ratings/songs",
            params={"ids": ",".join(ids)},
            with_user_token=True,
            allow_404=True,
        )
        if resp.status_code == 404:
            logger.info("评分接口返回 HTTP 404，视为该批次暂无评分并跳过")
            return {}
        payload = self._json(resp)
        data = payload.get("data")
        if not isinstance(data, list) or payload.get("next"):
            raise AppleMusicError("评分响应不完整，无法判断本批评分")
        ratings: dict[str, int] = {}
        for item in data:
            if not isinstance(item, Mapping):
                raise AppleMusicError("评分响应包含格式异常的条目")
            attrs = (
                item.get("attributes")
                if isinstance(item.get("attributes"), Mapping)
                else {}
            )
            cid = str(item.get("id") or "").strip() or extract_catalog_id(item)
            value = attrs.get("value")
            if (
                cid not in ids
                or isinstance(value, bool)
                or value not in (1, -1, "1", "-1")
            ):
                raise AppleMusicError("评分响应包含无法识别的曲目或评分")
            ratings[cid] = int(value)
        return ratings

    def check_library_presence(
        self, catalog_ids: Sequence[str], *, kind: str = "songs"
    ) -> dict[str, bool | None]:
        """调用 catalog?songs|albums&relate=library，三态判断曲目/专辑是否已在用户资料库中。

        返回本批每个请求 ID 的映射：
        - True ：响应包含该条目，且 relationships.library.data 为非空数组（已入库）；
        - False：响应包含该条目，且 relationships.library.data 明确是空数组（明确未入库）；
        - None ：响应缺项、relationships/library/data 缺失或结构异常（未知，不得当作未入库）。
        批次请求本身失败时抛异常，由调用方决定降级策略。
        """
        ids = list(dict.fromkeys(str(cid) for cid in catalog_ids if cid))
        if not ids:
            return {}
        kind_lower = kind.lower()
        if kind_lower in {"song", "songs"}:
            resource = "songs"
        elif kind_lower in {"album", "albums"}:
            resource = "albums"
        else:
            raise AppleMusicError(f"不支持的曲库资源类型：{kind}")
        path = f"/v1/catalog/{quote(self._storefront, safe='')}/{resource}"
        resp = self._request(
            "GET",
            path,
            params={"ids": ",".join(ids), "relate": "library"},
            with_user_token=True,
        )
        payload = self._json(resp)
        data = payload.get("data")
        presence: dict[str, bool | None] = {cid: None for cid in ids}
        if not isinstance(data, list):
            return presence
        requested = set(ids)
        for item in data:
            if not isinstance(item, Mapping):
                continue
            cid = str(item.get("id") or "").strip() or extract_catalog_id(item)
            if not cid or cid not in requested:
                continue
            relationships = item.get("relationships")
            if not isinstance(relationships, Mapping):
                presence[cid] = None
                continue
            library_rel = relationships.get("library")
            if not isinstance(library_rel, Mapping):
                presence[cid] = None
                continue
            library_data = library_rel.get("data")
            if not isinstance(library_data, list):
                presence[cid] = None
                continue
            presence[cid] = len(library_data) > 0
        return presence

    def library_item_exists(self, library_id: str, *, kind: str = "song") -> bool:
        """直接查询资料库条目是否存在（404=已删除）。用于修正 catalog relate=library 对部分专辑的漏报。"""
        lib_id = str(library_id or "").strip()
        if not lib_id:
            return False
        kind_lower = kind.lower()
        if kind_lower in {"song", "songs"}:
            resource = "songs"
        elif kind_lower in {"album", "albums"}:
            resource = "albums"
        else:
            raise AppleMusicError(f"不支持的资料库资源类型：{kind}")
        resp = self._request(
            "GET",
            f"/v1/me/library/{resource}/{quote(lib_id, safe='')}",
            with_user_token=True,
            allow_404=True,
        )
        return resp.status_code != 404

    def get_recently_added(self, limit: int = 25) -> list[RecentLibraryAdd]:
        """获取资料库最近添加（附带 catalog 关联以拿到 catalog_id），仅解析单曲与专辑。"""
        resp = self._request(
            "GET",
            "/v1/me/library/recently-added",
            params={"limit": limit, "include": "catalog"},
            with_user_token=True,
        )
        payload = self._json(resp)
        data = payload.get("data")
        if not isinstance(data, list):
            raise AppleMusicError("读取近期新增失败：响应缺少 data 数组")
        return parse_recently_added(data)

    # ---------- 歌单读写 ----------

    def get_library_playlist_tracks(
        self, playlist_id: str, *, max_pages: int = 20
    ) -> list[LibraryTrack]:
        """Return the complete, ordered playlist, or fail before any mutation."""
        playlist_path = f"/v1/me/library/playlists/{quote(playlist_id, safe='')}"
        tracks_path = f"{playlist_path}/tracks"
        resp = self._request("GET", tracks_path, params={"limit": 100}, allow_404=True)
        if resp.status_code == 404:
            # The web API can omit the tracks relationship for a new empty playlist.
            # Verify the playlist itself exists before treating this as empty.
            meta = self._request(
                "GET", playlist_path, params={"include": "tracks"}, allow_404=True
            )
            if meta.status_code == 404:
                raise AppleMusicError(
                    "找不到资料库歌单（HTTP 404）。请核对歌单 ID 和 Apple Music 账号。"
                )
            records = self._json(meta).get("data")
            record = (
                records[0] if isinstance(records, list) and len(records) == 1 else None
            )
            if not isinstance(record, Mapping) or record.get("id") != playlist_id:
                raise AppleMusicError("无法确认资料库歌单身份，已停止读取")
            relationships = record.get("relationships", {})
            tracks = (
                relationships.get("tracks", {})
                if isinstance(relationships, Mapping)
                else None
            )
            if (
                not isinstance(tracks, Mapping)
                or tracks.get("next")
                or tracks.get("data", []) != []
            ):
                raise AppleMusicError("曲目端点与歌单详情不一致，歌单内容不确定")
            count = record.get("attributes", {})
            if not isinstance(count, Mapping) or count.get("trackCount", 0) != 0:
                raise AppleMusicError("曲目端点与歌单计数不一致，歌单内容不确定")
            return []
        payload = self._json(resp)
        data = payload.get("data")
        if not isinstance(data, list):
            raise AppleMusicError(
                "读取歌单曲目失败：响应缺少 data 数组，歌单内容不确定"
            )
        raw_tracks: list[Any] = list(data)
        next_ref = payload.get("next")

        visited: set[str] = set()
        pages = 0
        while next_ref not in (None, ""):
            if not isinstance(next_ref, str):
                raise AppleMusicError(
                    "读取歌单曲目失败：分页 next 字段异常，歌单内容不确定"
                )
            next_ref = urljoin(str(resp.request.url), next_ref)
            if urlparse(next_ref).path != tracks_path:
                raise AppleMusicError("歌单分页链接指向其他资源，已停止读取")
            if next_ref in visited:
                raise AppleMusicError("读取歌单曲目失败：分页出现循环，歌单内容不确定")
            if pages >= max_pages:
                raise AppleMusicError(
                    "读取歌单曲目失败：分页超过上限，歌单内容可能不完整"
                )
            visited.add(next_ref)
            page_resp = self._request(
                "GET", next_ref, with_user_token=True, allow_404=True
            )
            if page_resp.status_code == 404:
                raise AppleMusicError(
                    "读取歌单曲目失败：后续分页返回 404，歌单内容不完整"
                )
            page_payload = self._json(page_resp)
            page_data = page_payload.get("data")
            if not isinstance(page_data, list):
                raise AppleMusicError(
                    "读取歌单曲目失败：后续分页缺少 data 数组，歌单内容不确定"
                )
            raw_tracks.extend(page_data)
            next_ref = page_payload.get("next")
            pages += 1

        tracks: list[LibraryTrack] = []
        for raw in raw_tracks:
            if not isinstance(raw, Mapping):
                raise AppleMusicError(
                    "读取歌单曲目失败：存在无法解析的条目，歌单内容不确定"
                )
            parsed = parse_library_track(raw)
            if parsed is None or not parsed.library_id.startswith("i."):
                raise AppleMusicError(
                    "读取歌单曲目失败：存在缺少资料库曲目标识的条目，歌单内容不确定"
                )
            tracks.append(parsed)
        return tracks

    def add_tracks_to_playlist(
        self,
        playlist_id: str,
        catalog_ids: Sequence[str],
        *,
        max_attempts: int = 1,
    ) -> None:
        """Append ordered batches. The pipeline handles uncertain results."""
        path = f"/v1/me/library/playlists/{quote(playlist_id, safe='')}/tracks"
        unique_ids = list(dict.fromkeys(str(cid) for cid in catalog_ids if cid))
        for start in range(0, len(unique_ids), PLAYLIST_BATCH_SIZE):
            batch = unique_ids[start : start + PLAYLIST_BATCH_SIZE]
            try:
                self._request(
                    "POST",
                    path,
                    json_body={"data": [{"id": cid, "type": "songs"} for cid in batch]},
                    with_user_token=True,
                    max_attempts=max_attempts,
                )
            except (AppleAuthExpiredError, AppleWriteError) as exc:
                if start and (isinstance(exc, AppleAuthExpiredError) or not exc.may_have_written):
                    # An earlier batch already succeeded. The caller cannot safely
                    # treat the whole operation as rejected or retry all its tracks.
                    raise AppleWriteError(
                        f"部分曲目批次已提交，后续批次被拒绝：{redact(str(exc))}",
                        may_have_written=True,
                        status_code=401
                        if isinstance(exc, AppleAuthExpiredError)
                        else exc.status_code,
                    ) from None
                raise
            logger.info(
                "已向歌单追加曲目（本批 %s 首，累计 %s/%s 首）",
                len(batch),
                min(start + len(batch), len(unique_ids)),
                len(unique_ids),
            )

    def remove_tracks_from_playlist(
        self,
        playlist_id: str,
        library_song_ids: Sequence[str],
        *,
        max_attempts: int = 1,
    ) -> None:
        """Remove library song IDs. The pipeline handles uncertain results."""
        path = f"/v1/me/library/playlists/{quote(playlist_id, safe='')}/tracks"
        unique_ids = list(dict.fromkeys(str(sid) for sid in library_song_ids if sid))
        for start in range(0, len(unique_ids), PLAYLIST_BATCH_SIZE):
            batch = unique_ids[start : start + PLAYLIST_BATCH_SIZE]
            self._request(
                "DELETE",
                path,
                # amp-api 的删除接口必须带 mode=all（与 Apple Music 网页端一致），
                # 否则可能返回 400 "No mode supplied"；ids[library-songs] 为 i.xxx 资料库曲目 ID。
                params={"ids[library-songs]": ",".join(batch), "mode": "all"},
                with_user_token=True,
                max_attempts=max_attempts,
            )
            logger.info(
                "已从歌单移除曲目（本批 %s 首，累计 %s/%s 首）",
                len(batch),
                min(start + len(batch), len(unique_ids)),
                len(unique_ids),
            )

    def update_playlist_description(self, playlist_id: str, description: str) -> None:
        path = f"/v1/me/library/playlists/{quote(playlist_id, safe='')}"
        self._request(
            "PATCH",
            path,
            json_body={"attributes": {"description": description}},
            with_user_token=True,
        )


def create_adapter(*, storefront: str) -> AppleMusicClient:
    """Return a web client without logging in or issuing requests at construction."""
    token = os.environ.get("APPLE_USER_TOKEN", "").strip()
    if not token:
        raise ConfigError(
            "缺少 APPLE_USER_TOKEN。请在私有仓库的 GitHub Actions Secrets "
            "或本地 .env 中填写自己的 Apple Music 网页会话凭据。"
        )
    if any(not 33 <= ord(char) <= 126 or char in "\"'" for char in token):
        raise ConfigError(
            "APPLE_USER_TOKEN 包含空格、引号或无效字符，请只复制请求头的值。"
        )
    return AppleMusicClient(user_token=token, storefront=storefront)
