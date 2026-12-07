"""Authenticated, stateless MCP tools for the race program's Firebase project."""

import logging
import os
from contextlib import asynccontextmanager
from urllib.parse import urlencode

import httpx
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.google import GoogleProvider
from fastmcp.server.dependencies import get_access_token

from bridge import BridgeError, Firestore


def create_server():
    # Token exchanges can include credentials in query strings. Keep URL logging off.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    project = os.environ["FIREBASE_PROJECT_ID"]
    key = os.environ["FIREBASE_WEB_API_KEY"]
    owner = os.environ["FIREBASE_OWNER_UID"]
    base = os.environ["BRIDGE_PUBLIC_URL"].rstrip("/")
    client_id = os.environ["GOOGLE_CLIENT_ID"]
    provider = GoogleProvider(
        client_id=client_id,
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        base_url=base,
        redirect_path="/auth/callback",
        forward_resource=False,
        required_scopes=["openid", "email", "profile"],
    )
    mcp = FastMCP("경마기록", auth=provider)

    @asynccontextmanager
    async def database():
        login = get_access_token()
        if not login or login.claims.get("aud") != client_id:
            raise ToolError("연결 도구에 Google 로그인이 필요합니다.")
        async with httpx.AsyncClient(timeout=20) as client:
            try:
                # Exchange this user's Google credential for a Firebase ID token.
                # Firestore consequently enforces the same UID rules as the web app.
                result = await client.post(
                    "https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp",
                    params={"key": key},
                    json={
                        "requestUri": base + "/auth/callback",
                        "postBody": urlencode(
                            {"providerId": "google.com", "access_token": login.token}
                        ),
                        "returnSecureToken": True,
                        "autoCreate": False,
                    },
                )
            except httpx.RequestError:
                raise ToolError(
                    "Firebase 로그인 서버 응답을 받지 못했습니다."
                ) from None
            if not result.is_success:
                raise ToolError(
                    f"Firebase 로그인 교환 실패 (HTTP {result.status_code}). 계정·승인 도메인·OAuth 설정을 확인하세요."
                )
            identity = result.json()
            if identity.get("localId") != owner or not identity.get("idToken"):
                raise ToolError("등록된 Firebase 사용자로 로그인해주세요.")
            try:
                yield Firestore(project, client, identity["idToken"])
            except BridgeError as exc:
                raise ToolError(str(exc)) from None

    @mcp.tool(annotations={"readOnlyHint": True})
    async def get_race_roster(race_date: str, track: str, race_no: int) -> dict:
        """한국 경주일(YYYY-MM-DD), 경마장, 경주번호로 저장된 편성의 마번과 마명을 조회합니다."""
        async with database() as db:
            return await db.roster(race_date, track, race_no)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False})
    async def check_race_connection() -> str:
        """연결 시험을 요청했을 때만 임시 문서 하나를 생성하고 재조회·검증한 뒤 삭제합니다."""
        async with database() as db:
            return await db.probe()

    return mcp


if __name__ == "__main__":
    create_server().run(
        transport="http",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        stateless_http=True,
    )
