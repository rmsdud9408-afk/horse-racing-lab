import asyncio
import json
import os
import unittest

import httpx

from bridge import BridgeError, Firestore


class ProbeFailures(unittest.IsolatedAsyncioTestCase):
    async def test_failure_never_reports_success(self):
        for fail in ("POST", "GET", "DELETE"):
            with self.subTest(fail=fail):
                stored = {}

                def handler(request):
                    operation = (
                        "DELETE"
                        if request.url.path.endswith(":commit")
                        else request.method
                    )
                    if operation == fail:
                        return httpx.Response(403)
                    if request.method == "POST" and not request.url.path.endswith(
                        ":commit"
                    ):
                        stored.update(json.loads(request.content))
                        stored["updateTime"] = "2026-01-01T00:00:00Z"
                    if request.method == "GET" and not stored:
                        return httpx.Response(404)
                    if request.url.path.endswith(":commit"):
                        stored.clear()
                    return httpx.Response(200, json=stored)

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(handler)
                ) as client:
                    with self.assertRaises(BridgeError) as error:
                        await Firestore("demo", client, "test").probe()
                    self.assertNotIn("시험 완료", str(error.exception))
                    self.assertIn(
                        {"GET": "재조회", "DELETE": "정리", "POST": "쓰기"}[fail],
                        str(error.exception),
                    )

    async def test_lost_write_response_cleans_only_own_probe(self):
        stored = {}

        def handler(request):
            if request.method == "POST" and not request.url.path.endswith(":commit"):
                stored.update(json.loads(request.content))
                stored["updateTime"] = "2026-01-01T00:00:00Z"
                raise httpx.ReadTimeout("mock")
            if request.url.path.endswith(":commit"):
                self.assertEqual(
                    json.loads(request.content)["writes"][0]["currentDocument"][
                        "updateTime"
                    ],
                    stored["updateTime"],
                )
                stored.clear()
            return httpx.Response(200, json=stored)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaisesRegex(BridgeError, "쓰기 확인 실패"):
                await Firestore("demo", client, "test").probe()
        self.assertFalse(stored)


@unittest.skipUnless(
    os.getenv("LOCAL_EMULATOR_TEST") == "1", "로컬 Firestore 에뮬레이터 필요"
)
class EmulatorTest(unittest.IsolatedAsyncioTestCase):
    async def test_two_races_and_probe(self):
        from uuid import uuid4

        # Always use a disposable demo project on loopback, even if production env vars exist.
        async with httpx.AsyncClient() as client:
            db = Firestore("demo-" + uuid4().hex[:16], client, "owner")
            db.url = "http://127.0.0.1:18121/v1/" + db.root
            day = "2026-12-05"
            for ident, track, horse in [
                ("s", "서울", "서울샘플"),
                ("b", "부경", "부산샘플"),
            ]:
                await db.request(
                    "PATCH",
                    "/horses/" + ident,
                    json={"fields": {"name": {"stringValue": horse}}},
                )
                await db.request(
                    "PATCH",
                    "/predictions/" + ident,
                    json={
                        "fields": {
                            "date": {"stringValue": day},
                            "track": {"stringValue": track},
                            "raceNo": {"integerValue": "5"}
                            if ident == "s"
                            else {"stringValue": "05"},
                            "runners": {
                                "arrayValue": {
                                    "values": [
                                        {
                                            "mapValue": {
                                                "fields": {
                                                    "horseId": {"stringValue": ident},
                                                    "gate": {"stringValue": "2"},
                                                }
                                            }
                                        }
                                    ]
                                }
                            },
                        }
                    },
                )
            seoul, busan = await asyncio.gather(
                db.roster(day, "서울", 5), db.roster(day, "부산", 5)
            )
            self.assertEqual(seoul["출전마"], [{"마번": "2", "마명": "서울샘플"}])
            self.assertEqual(busan["출전마"], [{"마번": "2", "마명": "부산샘플"}])
            with self.assertRaisesRegex(BridgeError, "없습니다"):
                await db.roster(day, "서울", 6)
            results = await asyncio.gather(db.probe(), db.probe())
            self.assertTrue(all("삭제 확인" in result for result in results))
            self.assertFalse((await db.request("GET", "/meta")).get("documents"))


if __name__ == "__main__":
    unittest.main()
