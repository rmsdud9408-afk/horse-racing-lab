"""Operations available from a race chat. All Firestore reads use the user's token."""

from datetime import date
from urllib.parse import quote
from uuid import uuid4

import httpx

BUSAN = ("부산경남", "부산", "부경", "부산영남", "영남")
TRACKS = ("서울", "제주", "영천", *BUSAN)


class BridgeError(Exception):
    pass


class FirestoreError(BridgeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Firestore HTTP {status}")


def values_filter(field, values):
    encoded = [
        {"integerValue": str(v)} if isinstance(v, int) else {"stringValue": v}
        for v in values
    ]
    if len(encoded) == 1:
        return {
            "fieldFilter": {
                "field": {"fieldPath": field},
                "op": "EQUAL",
                "value": encoded[0],
            }
        }
    return {
        "fieldFilter": {
            "field": {"fieldPath": field},
            "op": "IN",
            "value": {"arrayValue": {"values": encoded}},
        }
    }


def decode(value):
    if "arrayValue" in value:
        return [decode(v) for v in value["arrayValue"].get("values", [])]
    if "mapValue" in value:
        return fields(value["mapValue"])
    if "integerValue" in value:
        return int(value["integerValue"])
    return next(iter(value.values()), None)


def fields(document):
    return {key: decode(value) for key, value in document.get("fields", {}).items()}


class Firestore:
    def __init__(self, project, client, token):
        self.root = f"projects/{project}/databases/(default)/documents"
        self.client = client
        self.url = "https://firestore.googleapis.com/v1/" + self.root
        self.headers = {"Authorization": "Bearer " + token}

    async def request(self, method, suffix, **kwargs):
        try:
            response = await self.client.request(
                method, self.url + suffix, headers=self.headers, **kwargs
            )
        except httpx.RequestError:
            raise BridgeError("Firestore 응답을 받지 못했습니다.") from None
        if not response.is_success:
            raise FirestoreError(response.status_code)
        return response.json()

    async def roster(self, race_date, track, race_no):
        try:
            if date.fromisoformat(race_date).isoformat() != race_date:
                raise ValueError
        except ValueError:
            raise BridgeError("날짜는 YYYY-MM-DD 형식이어야 합니다.") from None
        if track not in TRACKS or race_no <= 0:
            raise BridgeError("경마장과 양의 정수 경주번호를 확인하세요.")
        tracks = BUSAN if track in BUSAN else (track,)
        numbers = list(dict.fromkeys([race_no, str(race_no), f"{race_no:02}"]))
        query = {
            "from": [{"collectionId": "predictions"}],
            "select": {
                "fields": [{"fieldPath": key} for key in ("runners", "_deleted")]
            },
            "where": {
                "compositeFilter": {
                    "op": "AND",
                    "filters": [
                        values_filter("date", [race_date]),
                        values_filter("track", tracks),
                        values_filter("raceNo", numbers),
                    ],
                }
            },
        }
        rows = await self.request("POST", ":runQuery", json={"structuredQuery": query})
        races = [fields(row["document"]) for row in rows if "document" in row]
        races = [p for p in races if not p.get("_deleted")]
        if not races:
            raise BridgeError("해당 날짜·경마장·경주번호의 저장된 편성이 없습니다.")
        if len(races) != 1:
            raise BridgeError(
                "같은 경주에 편성이 여러 건입니다. 원본 프로그램에서 확인하세요."
            )
        runners = races[0].get("runners") or []
        if not runners:
            raise BridgeError("저장된 편성에 출전마 명단이 없습니다.")
        ids = sorted({str(r["horseId"]) for r in runners if r.get("horseId")})
        if any("/" in ident for ident in ids):
            raise BridgeError("마필 ID 형식이 올바르지 않습니다.")
        names = {}
        if ids:
            docs = await self.request(
                "POST",
                ":batchGet",
                json={
                    "documents": [self.root + "/horses/" + ident for ident in ids],
                    "mask": {"fieldPaths": ["name", "_deleted"]},
                },
            )
            for row in docs:
                if "found" in row:
                    horse = row["found"]
                    data = fields(horse)
                    if not data.get("_deleted"):
                        names[horse["name"].rsplit("/", 1)[1]] = data.get("name")
        roster = [
            {
                "마번": str(r.get("gate") or ""),
                "마명": names.get(str(r.get("horseId"))) or "(마명 확인 필요)",
            }
            for r in runners
        ]
        roster.sort(
            key=lambda r: int(r["마번"]) if r["마번"].isdecimal() else float("inf")
        )
        return {
            "날짜": race_date,
            "경마장": tracks[0],
            "경주번호": race_no,
            "출전마": roster,
        }

    async def probe(self):
        ident = "_chat_probe_" + uuid4().hex
        suffix = "/meta/" + quote(ident)
        marker = uuid4().hex
        stage = "쓰기"
        problem = None
        try:
            await self.request(
                "POST",
                "/meta",
                params={"documentId": ident},
                json={"fields": {"marker": {"stringValue": marker}}},
            )
            stage = "서버 재조회"
            document = await self.request("GET", suffix)
            if fields(document).get("marker") != marker:
                raise BridgeError("재조회한 값이 다릅니다.")
        except BridgeError as exc:
            problem = f"{stage} 확인 실패 ({exc})"
        # A lost response can mean the write reached the server. Remove only this call's marker.
        if problem:
            try:
                document = await self.request("GET", suffix)
            except BridgeError as exc:
                if isinstance(exc, FirestoreError) and exc.status == 404:
                    raise BridgeError(problem) from None
                raise BridgeError(
                    f"{problem}. 임시 문서 확인 필요: meta/{ident}"
                ) from None
            if fields(document).get("marker") != marker:
                raise BridgeError(f"{problem}. 시험값과 달라 삭제하지 않았습니다.")
        try:
            await self.request(
                "POST",
                ":commit",
                json={
                    "writes": [
                        {
                            "delete": self.root + suffix,
                            "currentDocument": {"updateTime": document["updateTime"]},
                        }
                    ]
                },
            )
        except BridgeError as exc:
            raise BridgeError(
                f"{problem or '서버 재조회 성공'}. 임시 문서 정리 미확인: meta/{ident} ({exc})"
            ) from None
        if problem:
            raise BridgeError(problem + ". 임시 문서는 정리했습니다.")
        return "연결 시험 완료 · 임시 문서 쓰기, 서버 재조회 일치, 삭제 확인"
