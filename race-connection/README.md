# 경마기록 연결 시험

ChatGPT에서 호출할 수 있는 원격 MCP 도구 두 개를 제공한다. 경주방마다 날짜·경마장·경주번호를 요청 인자로 받는다. 현재 사용 중인 웹 프로그램과 같은 Firestore 기본 데이터베이스를 사용한다.

| 도구 | 시험할 내용 |
| --- | --- |
| `get_race_roster` | `predictions`에서 경주를 찾아 `runners[].gate`와 `horses/{horseId}.name`을 마번순으로 반환한다. 삭제 표시된 편성은 제외하고, 같은 경주에 유효한 편성이 여러 개면 확인을 요청한다. |
| `check_race_connection` | 매 요청에 고유한 `meta/_chat_probe_…` 문서를 생성하고 서버에서 값을 대조한 뒤 해당 버전의 문서를 삭제한다. 세 단계가 성공하면 완료를 반환한다. 정리를 확인하지 못하면 문서 경로를 오류에 표시한다. |

## 연결 준비

Python 3.12와 HTTPS로 접근 가능한 서버가 필요하다. 기존 GitHub Pages는 정적 HTML을 제공하고, 이 Python 서버는 별도 프로세스로 실행한다. 프로젝트 ID는 데이터베이스를 지정한다. 접근 권한은 사용자가 Google로 로그인한 뒤 기존 Firebase 사용자 ID와 Firestore 보안 규칙으로 확인한다.

1. 기존 Firebase 프로젝트의 웹 앱 설정에서 프로젝트 ID와 웹 API 키를 확인한다. Authentication의 Users에서 프로그램을 쓰는 계정의 UID를 확인한다. 기존 Google 로그인 제공자를 사용한다.
2. 같은 Google Cloud 프로젝트에서 Firebase Google 로그인 제공자에 등록된 웹 OAuth 클라이언트를 사용한다. 공개 HTTPS 주소의 `/auth/callback`을 해당 클라이언트의 승인된 리디렉션 URI에 추가하고, 서버 도메인을 Firebase Authentication의 승인된 도메인에 추가한다. 기존 리디렉션 주소는 유지한다.
3. 아래 값을 서버 실행 환경에 설정한다. OAuth 클라이언트 비밀은 호스팅 환경의 비밀 설정에 넣는다. 기존 Firestore 규칙이 해당 UID에 `predictions`·`horses` 읽기와 시험용 `meta` 문서의 생성·읽기·삭제를 허용해야 한다.

| 환경 변수 | 값 |
| --- | --- |
| `FIREBASE_PROJECT_ID`, `FIREBASE_WEB_API_KEY` | 기존 Firebase 웹 앱의 projectId, apiKey |
| `FIREBASE_OWNER_UID` | 기존 프로그램을 쓰는 Firebase 사용자 UID |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | 위 Google OAuth 웹 클라이언트의 ID, 비밀 |
| `BRIDGE_PUBLIC_URL` | 서버 루트 HTTPS 주소. 예시 값은 `https://race.example.org` |
| `HOST`, `PORT` | 기본값은 `127.0.0.1`, `8000`. 컨테이너의 수신 주소는 호스팅 환경에 맞춰 지정한다. |
| `FASTMCP_HOME` | OAuth 연결 상태를 유지할 서버 전용 영구 저장 경로. 첫 시험은 단일 서버 인스턴스로 실행한다. |

이 폴더에서 실행한다.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

## 집에서 확인할 순서

1. 원격 MCP를 지원하는 클라이언트 또는 ChatGPT의 연결 플러그인에 `https://서버주소/mcp`를 연결한다. 인증 방식은 OAuth이다. 위 Google 클라이언트 비밀은 서버용이다. ChatGPT에서 쓸 수 있는 등록 방식은 계정과 워크스페이스에 따라 다르다. Sites 플러그인을 이용할 경우에도 이 서버의 인증된 도구 연결과 설치가 필요하다.
2. 기존 프로그램에 쓰던 계정으로 Google 로그인을 완료한다. 첫 방에서 실제로 저장된 경주의 날짜·경마장·경주번호를 지정하고 기존 화면의 마번과 마명을 대조한다.
3. 연결 시험을 명시적으로 요청해 임시 문서 쓰기·재조회·삭제 확인을 받는다. 다음 방에서는 다른 경주를 지정해 같은 계정 연결이 재사용되는지 확인한다.
4. Firestore HTTP 403은 권한을, HTTP 400은 프로젝트의 쿼리·인덱스 설정을 포함한 요청 조건을 확인한다. 날짜는 한국 경주일 기준으로 보낸다.

## 개발 검증

`python -m unittest -v`로 쓰기·읽기·삭제 거부와 응답 유실을 재현한다. 로컬 Firestore 에뮬레이터를 127.0.0.1의 18121 포트에서 실행하고 `LOCAL_EMULATOR_TEST=1 python -m unittest -v`를 사용하면 별도의 임시 demo 프로젝트에서 동시 경주 조회와 임시 문서 정리도 검증한다.
