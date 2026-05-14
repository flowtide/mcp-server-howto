# mcp-server-howto

MCP 서버를 구축할 때 감사(audit) 로그와 모니터링을 함께 구성해 보는 예제 프로젝트입니다.

이 저장소는 FastMCP 기반 MCP 서버, PostgreSQL 감사 DB, Redis, Prometheus, Grafana를 Docker Compose로 함께 실행할 수 있게 구성되어 있습니다. 목적은 운영용 완제품을 바로 제공하는 것보다, MCP 서버에 감사 추적과 지표 수집을 붙이는 흐름을 직접 확인하는 데 있습니다.

## 빠른 시작

### 1. 요구사항 확인

- Docker 24+
- Docker Compose 2.20+
- Python 3.12+
- uv

### 2. 환경 변수 파일 준비

```bash
cp .env.example .env
```

로컬 Docker Compose 실행은 기본 설정으로 바로 동작하도록 구성되어 있습니다. 값을 바꿔 실험하려면 `.env`와 `docker-compose.yml`의 설정을 함께 확인하세요.

이 프로젝트의 PostgreSQL 컨테이너는 17 버전을 사용합니다. 이전 버전으로 만든 로컬 DB 볼륨이 남아 있으면 기동이 실패할 수 있으니, 실습 데이터를 초기화해도 되는 경우 `docker compose down -v` 후 다시 시작하세요.

### 3. 빌드 전 포트 확인

Docker host에서 사용할 포트가 이미 점유되어 있으면 `docker compose up` 단계에서 실패할 수 있습니다. 빌드 전에 `nc`로 확인합니다.

```bash
for port in 18000 15432 16379 19090 13000; do
  nc -z localhost "$port" \
    && echo "IN USE  : $port" \
    || echo "AVAILABLE: $port"
done
```

모두 `AVAILABLE`로 나오면 다음 단계로 진행합니다. `IN USE`가 있으면 해당 프로세스를 종료하거나 `docker-compose.yml`의 host 포트를 변경하세요.

### 4. 전체 스택 실행

```bash
docker compose up --build -d
```

실행 상태 확인:

```bash
docker compose ps
```

### 5. 기본 동작 확인

```bash
curl http://localhost:18000/healthz
curl http://localhost:18000/readyz
curl http://localhost:18000/metrics | head
```

주요 접속 URL:

| 대상 | URL |
|---|---|
| MCP endpoint | `http://localhost:18000/mcp/` |
| Metrics | `http://localhost:18000/metrics` |
| Prometheus | `http://localhost:19090` |
| Grafana | `http://localhost:13000` |

Grafana 로컬 기본 계정은 `admin` / `Grafana@2024!` 입니다.

### 6. Codex에 MCP 서버 추가

Codex에서 이 프로젝트의 MCP 서버를 사용하려면, 서버가 실행 중인 상태에서 streamable HTTP endpoint를 등록합니다.

```bash
codex mcp add mcp-server-howto --url http://localhost:18000/mcp/
```

등록 확인:

```bash
codex mcp list
codex mcp get mcp-server-howto
```

등록 후에는 Codex 세션을 재시작하는 것이 안전합니다.

등록을 제거하려면:

```bash
codex mcp remove mcp-server-howto
```

### 7. 테스트 실행

Python 의존성을 설치한 뒤 테스트를 실행합니다.

```bash
uv sync --extra dev
uv run pytest
```

또는 이미 필요한 패키지가 설치된 환경이라면:

```bash
python -m pytest
```

### 8. 종료

```bash
docker compose down
```

DB 볼륨까지 초기화하려면:

```bash
docker compose down -v
```

## 참고 문서

자세한 내용은 아래 문서를 참고하세요.

- [DEPLOY_AND_OPS.md](./DEPLOY_AND_OPS.md): 로컬 실행, 포트, 테스트, 모니터링, 운영 Runbook
- [python_mcp_implementation_guide.md](./python_mcp_implementation_guide.md): Python MCP 서버 구현 가이드와 예제 구성 설명
