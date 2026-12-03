# OSPSD Team 3: A Component-Based Cloud Storage Client

[![CircleCI](https://circleci.com/gh/Shreyas191/OSPSD-Team-3.svg?style=shield)](https://circleci.com/gh/Shreyas191/OSPSD-Team-3)
[![Coverage](https://img.shields.io/badge/coverage-85%2B%25-brightgreen)](https://circleci.com/gh/Shreyas191/OSPSD-Team-3)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://python.org)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

This repository builds a component-based document storage client in Python. It defines a provider-agnostic cloud storage API and implements it on top of the Dropbox API, so files and folders can be created, read, updated, and deleted through one stable interface.

**Vertical:** Document Storage · **Provider:** Dropbox · **Contributor guide:** [`AGENTS.md`](AGENTS.md) · **Workflow:** [`docs/workflow.md`](docs/workflow.md)

The project emphasizes a strict separation of concerns, dependency injection, and a comprehensive, automated toolchain to enforce code quality and best practices.

## Team Members

| Net ID  | Name           |
|---------|----------------|
| zr2197  | Zesan Rahman   |
| jq2272  | Jing Qian      |
| am15464 | Ashik John     |
| sk12898 | Shreyas Kaldate|
| vhw2009 | Victor Wang    |

## Course Autopilot (HW3 Milestone 2)

**Course Autopilot** turns a student's syllabus into a plan they approve: an event in their Google Calendar for each deadline, a card on their Trello list for each assignment, and a course plan document in their Dropbox. An assistant reads the course's documents and proposes every change; nothing is added until the student reviews and approves it.

- **Try it:** <https://course-web-demo-423718180353.us-central1.run.app>. Start with the [getting-started page](https://course-web-demo-423718180353.us-central1.run.app/getting-started). Sign-in works only for Google accounts on our testers list, while the Google app is in Testing.
- **Report a problem:** the link in every page's footer opens a GitHub issue.
- **How it's built:** an interface (`course_web`), an agent service (`course_agent_service`) and the API service (`cloud_storage_service`, below), with Neon Postgres; Gemini as the model; each student's own Dropbox, Trello (Team 4's package) and Google Calendar (Team 5's package). [`DESIGN.md`](DESIGN.md), Milestone 2 chapter, traces it end to end.
- **Evidence:**
  - the [S1](docs/s1-evaluation.md) and [S3](docs/s3-evaluation.md) evaluations with the real model, and the [adversarial evaluation](docs/adversarial-evaluation.md);
  - the [security tests](docs/security-tests.md), T1–T14, with two users;
  - the [launch-readiness record](docs/readiness.md), [rollout plan](docs/rollout.md), [failure analysis](docs/failure-analysis.md), [load test plan](docs/load-test.md) and [runbook](docs/runbook.md);
  - the [assumption tests](docs/assumption-tests.md).
- **Tracker:** [Team 3 HW3 product](https://github.com/users/Shreyas191/projects/2).
- **Code:** each service's README: [`course_web`](src/course_web/README.md), [`course_agent_service`](src/course_agent_service/README.md), [`cloud_storage_service`](src/cloud_storage_service/README.md), [`course_autopilot_store`](src/course_autopilot_store/README.md). Their entry points are `web_main.py`, `agent_main.py` and `main.py`.

## Start here

The sections below are the HW2 storage service, which Course Autopilot's API service grew from and still serves: an HTTP service for storing files in Dropbox.

- **Run it:** `uv run python main.py`, then open <http://127.0.0.1:8000/docs> (after the setup below).
- **Follow a request through the code:**
  1. [`routes.py`](src/cloud_storage_service/src/cloud_storage_service/routes.py): one function per HTTP route, each calling one `Client` method.
  2. [`client.py`](src/cloud_storage_client_api/src/cloud_storage_client_api/client.py): the provider-independent `Client` contract and the exceptions each method raises.
  3. [`dropbox_impl.py`](src/dropbox_client_impl/src/dropbox_client_impl/dropbox_impl.py): `DropboxClient`, which makes the Dropbox SDK call.
  4. [`dropbox_client_impl/errors.py`](src/dropbox_client_impl/src/dropbox_client_impl/errors.py) turns Dropbox failures into those exceptions, and [`cloud_storage_service/errors.py`](src/cloud_storage_service/src/cloud_storage_service/errors.py) turns the exceptions into HTTP error responses.
- **Use it:** [`TUTORIAL.md`](TUTORIAL.md) runs every operation with real requests and responses.
- **Design:** [`DESIGN.md`](DESIGN.md) (HW3 composition) and [the HW2 storage service design](docs/design-hw2.md), including what changed while building it.
- **Operate the deployed service** (what runs, which version, health, logs, rollback): [`docs/operations.md`](docs/operations.md).
- **Contribute:** read [`AGENTS.md`](AGENTS.md) for the code map, constraints and checks.

## HTTP API

The service implements the Document Storage vertical's shared contract ([Dayana20/ospsd26-cloud-storage](https://github.com/Dayana20/ospsd26-cloud-storage), tag `0.3.1`). Teams 1 and 6 serve the same routes with other providers. Paths go in `?path=`, and the leading `/` is optional.

| Operation | Route | Success |
|---|---|---|
| Create a file (never overwrites) | `POST /files` (multipart `file`, `path`) | `201` file info |
| Replace a file (never creates) | `PUT /files` (multipart `file`, `path`) | `200` file info |
| Metadata | `GET /files/metadata?path=` | `200` file info |
| Download | `GET /files/download?path=` | `200` bytes |
| List a folder | `GET /files?path=` | `200` array sorted by path |
| Move or rename a file | `PATCH /files?path=` with `{"new_path": ...}` | `200` file info |
| Delete a file or folder | `DELETE /files?path=` | `204` |
| Health | `GET /health`, `GET /health/provider` | `200 {"status":"ok"}` |

File info is `{"id", "name", "path", "size", "modified_at", "etag"}`, and list entries add `"type"`. Every error is `{"error": {"code", "message"}}`; the codes are listed in [`TUTORIAL.md`](TUTORIAL.md#how-errors-look). Team 3 also keeps these extensions: `POST /files/upload`, `POST /files/move`, `POST /files/rename`, `POST /files/copy`, `POST /folders/create` and `GET /files/search`.

```console
$ curl -s -X POST "$B/files" -F file=@report.txt -F path=/ospsd-tutorial/Docs/report.txt
{"id":"id:KzOOg5ouvzUAAAAAAAABlQ","name":"report.txt","path":"/ospsd-tutorial/Docs/report.txt","size":19,"modified_at":"2026-11-11T22:39:13Z","etag":"0166007dd41306800000003923a8b33"}
$ curl -s "$B/files/metadata?path=/ospsd-tutorial/Docs/missing.txt"
{"error":{"code":"not_found","message":"No file or folder at '/ospsd-tutorial/Docs/missing.txt'"}}
```

### Composed workflow (HW3)

`POST /workflows/bug-report` with `{"title", "description", "reporter"}` saves the report in Dropbox, opens an issue (Team 4's Trello implementation) and books a triage event (Team 5's Google Calendar implementation), each through its shared contract, and returns all three records (`201`). If a step fails, the earlier steps are undone and the error names the failed `step`. Which team's implementation runs is configuration (`ISSUE_TRACKER_IMPL`, `CALENDAR_IMPL`). Usage, errors and retry behaviour: [docs/composed-workflow.md](docs/composed-workflow.md).

## Deployed service

| Environment | URL | Deployed from |
|---|---|---|
| test | <https://cloud-storage-service-test-gyesjhieva-uc.a.run.app> (Swagger UI at `/docs`) | every push to `hw2` |
| demo | <https://cloud-storage-service-demo-gyesjhieva-uc.a.run.app> | every push to `hw2`, after the same release passed its smoke check on test |

Both run on Google Cloud Run in project `ospsd-team3`, created with OpenTofu from [`infra/`](infra/). Both use the same Dropbox app and account, so they share their files ([#156](https://github.com/Shreyas191/OSPSD-Team-3/issues/156)). The services don't authenticate callers, so treat anything stored there as public. Owner: Shreyas Kaldate. Teardown: Dec 18, 2026 ([`docs/teardown.md`](docs/teardown.md)).

## Using the package from another project

To call Dropbox in-process instead of over HTTP, install `dropbox_client_impl` and use `DropboxDocumentStorage`, which implements the shared `cloud_storage_api.DocumentStorage` contract (tag `0.3.1`). Pin tag `v0.3.0`, the first release that includes it (`v0.2.0` predates it).

Install the three packages explicitly and pass `--no-sources`. Our `pyproject.toml` files point some dependencies at uv sources, and one of those sources is local to this repository, so the install fails without the flag.

```bash
uv pip install --no-sources \
  "cloud-storage-api @ git+https://github.com/Dayana20/ospsd26-cloud-storage@0.3.1#subdirectory=src/cloud_storage_api" \
  "cloud-storage-client-api @ git+https://github.com/Shreyas191/OSPSD-Team-3@v0.3.0#subdirectory=src/cloud_storage_client_api" \
  "dropbox-client-impl @ git+https://github.com/Shreyas191/OSPSD-Team-3@v0.3.0#subdirectory=src/dropbox_client_impl"
```

The packages declare Python 3.12 or newer, but CI and the deployed service run 3.14, so only 3.14 is tested.

Use your own Dropbox app and account; we don't share ours. Create the app as in [`src/dropbox_client_impl/README.md`](src/dropbox_client_impl/README.md#1-create--configure-the-dropbox-app-once-per-team). Then set `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET` and `DROPBOX_REDIRECT_URI` in the environment or in a `.env` file in the working directory, and authorize once:

```bash
python -m dropbox_client_impl login   # saves a refresh token to .dropbox_token.json (keep it out of git)
python -m dropbox_client_impl check   # prints the connected account
```

In a deployment, set `DROPBOX_REFRESH_TOKEN` instead of shipping the token file.

```python
from cloud_storage_api import NotFoundError
from dropbox_client_impl import DropboxDocumentStorage

storage = DropboxDocumentStorage()  # raises DropboxAuthError, naming the missing variables, if not configured
storage.check_health()
storage.create("/my-folder/notes.txt", b"hello")
print([f.name for f in storage.list_files("/my-folder")])
try:
    storage.get_metadata("/my-folder/missing.txt")
except NotFoundError:
    ...
```

Errors are the contract's `cloud_storage_api` exceptions (`NotFoundError`, `ConflictError`, `InvalidRequestError` and the rest). Paths are absolute, start with `/` and never name the root. With an App folder app, `/` is that app folder.

## Architectural Philosophy

This project is built on the principle of "programming integrated over time." The architecture is designed to combat complexity and ensure the system is maintainable and evolvable.

-   **Component-Based Design:** The system is broken down into distinct, self-contained components. Each component has a single responsibility and can be "forklifted" out of this project to be used in another with minimal effort.
-   **Interface-Implementation Separation:** Every piece of functionality is defined by an abstract **contract** implemented as an ABC (the "what") and fulfilled by a concrete **implementation** (the "how"). This decouples our business logic from specific technologies (like Dropbox).
-   **Dependency Injection:** Implementations are "injected" into the abstract contracts at runtime. This means consumers of the API only ever depend on the stable interface, not the volatile implementation details.

## Core Components

The project is a `uv` workspace containing three packages:

1.  **`cloud_storage_client_api`**: Defines the abstract `Client` and `File` base classes (ABCs). This is the contract for what a cloud storage client can do: upload, replace, create folders, copy, download, get metadata, list, search, rename, move, delete, and check health. The HTTP service still uses it. The vertical's shared Python package (`cloud_storage_api`, contract tag `0.3.1`) is pinned in `dropbox_client_impl`, which implements it as `DropboxDocumentStorage` (see [Using the package from another project](#using-the-package-from-another-project)).
2.  **`dropbox_client_impl`**: Provides the `DropboxClient` class, a concrete implementation that uses the Dropbox Python SDK to perform the actions defined in the `Client` abstraction.

3.  **`cloud_storage_service`**: A FastAPI app that exposes the `Client` operations over HTTP. Routes depend only on the abstract `Client`. See [`src/cloud_storage_service/README.md`](src/cloud_storage_service/README.md) for the endpoint contracts.

See [`src/dropbox_client_impl/README.md`](src/dropbox_client_impl/README.md) for the Dropbox endpoint each method maps to.

## Project Structure

```
OSPSD-Team-3/
├── src/                          # Source packages (uv workspace members)
│   ├── cloud_storage_client_api/ # Abstract Client and File base classes (ABCs)
│   ├── dropbox_client_impl/      # Dropbox-specific client implementation
│   └── cloud_storage_service/    # FastAPI HTTP service
├── tests/                        # Integration and E2E tests
│   ├── integration/              # Component integration tests
│   └── e2e/                      # End-to-end application tests
├── docs/                         # Documentation source files
├── infra/                        # OpenTofu: Cloud Run, registry, secrets, telemetry
├── scripts/                      # Image build, deploy, smoke check, SLO and fault tools
├── .circleci/                    # CircleCI configuration
├── main.py                       # Entry point: starts the HTTP service
├── pyproject.toml               # Project configuration (dependencies, tools)
├── uv.lock                      # Locked dependency versions
├── .env                         # Dropbox app config (local only, see .env.example)
└── .dropbox_token.json          # OAuth refresh token written by `login` (local only)
```

## Project Setup

### 1. Prerequisites

-   Python 3.14 for development and the service (`uv` installs it from `.python-version`). The packages other teams install, `cloud-storage-client-api` and `dropbox-client-impl`, still support Python 3.12 or higher.
-   `uv` – A fast, all-in-one Python package manager.

### 2. Initial Setup

1.  **Install `uv`:**
    ```bash
    # macOS / Linux
    curl -LsSf https://astral.sh/uv/install.sh | sh
    # Windows (PowerShell)
    irm https://astral.sh/uv/install.ps1 | iex
    ```

2.  **Clone the Repository:**
    ```bash
    git clone https://github.com/Shreyas191/OSPSD-Team-3.git
    cd OSPSD-Team-3
    ```

3.  **Create and Sync the Virtual Environment:**
    This single command creates a `.venv` folder and installs all packages (including workspace members and development tools) defined in `uv.lock`.
    ```bash
    uv sync --all-packages --extra dev
    ```

4.  **Connect Your Dropbox Account (OAuth 2.0):**
    -   You need the team's Dropbox app (see [`src/dropbox_client_impl/README.md`](src/dropbox_client_impl/README.md#authentication-oauth-20) for how it is created). Its redirect URI must be `http://localhost:8080/oauth/callback`.
    -   **Required app permissions** (Permissions tab): `account_info.read`, `files.metadata.read`, `files.metadata.write`, `files.content.read`, `files.content.write`. After changing permissions, click **Submit** and run `login` again; existing tokens keep their old permissions.
    -   Use a dedicated test Dropbox account (or an app with **App folder** access), since tests and demos create, move and delete files.
    -   Copy `.env.example` to `.env` and fill in `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET`, and `DROPBOX_REDIRECT_URI`.
    -   Run `uv run python -m dropbox_client_impl login`. Your browser opens Dropbox; sign in and click **Allow**. The credentials are saved to `.dropbox_token.json` and renewed automatically.
    -   Verify it works: `uv run python -m dropbox_client_impl`
    -   **CI/CD**: set `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET`, and `DROPBOX_REFRESH_TOKEN` as environment variables instead (see `docs/circleci-setup.md`).
    -   **Important:** `.env` and `.dropbox_token.json` contain secrets, are ignored by `.gitignore`, and must never be committed.

5.  **Activate the Virtual Environment:**
    ```bash
    # macOS / Linux
    source .venv/bin/activate
    # Windows (PowerShell)
    .venv\Scripts\Activate.ps1
    ```

6.  **Check the Setup:**
    Start the service, then open <http://127.0.0.1:8000/docs> and try `GET /files` with `path=/`:
    ```bash
    uv run python main.py
    ```

### 3. Cleanup

-   **Test data:** integration tests create a uniquely named `/ospsd-it-…` folder and delete it when they finish. If a run is interrupted, delete any leftover `/ospsd-it-…` folders in Dropbox by hand. Files you create while trying the service manually are not cleaned up automatically.
-   **Credentials:** `uv run python -m dropbox_client_impl logout` revokes the token and deletes `.dropbox_token.json`. Delete `.env` if you no longer need it.
-   **Environment:** remove the virtual environment with `rm -rf .venv`, and tool caches with `rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage`.

## Development Workflow

See [`docs/workflow.md`](docs/workflow.md) for how issues, reviews, merges and releases work, and [`AGENTS.md`](AGENTS.md) for the code map and contribution rules.

All commands should be run from the project root with the virtual environment activated.

### Running the Application

To run the HTTP service (Swagger UI at `http://127.0.0.1:8000/docs`; `HOST` and `PORT` change the address):
```bash
uv run python main.py
```

While developing, reload on every code change:
```bash
uv run uvicorn cloud_storage_service.app:app --reload
```

To build and run the container image (tagged with the commit SHA), see [`docs/deployment.md`](docs/deployment.md):
```bash
scripts/build_image.sh
```

### Running the Toolchain

-   **Linting & Formatting (Ruff):**
    The project uses Ruff with comprehensive rules configured in `pyproject.toml`.
    ```bash
    # Check for issues
    uv run ruff check .
    # Automatically fix issues
    uv run ruff check . --fix
    # Check formatting
    uv run ruff format --check .
    # Apply formatting
    uv run ruff format .
    ```

-   **Static Type Checking (MyPy):**
    ```bash
    uv run mypy src tests
    ```

-   **Testing (Pytest):**

    I'd recommend only running: `uv run pytest src/ tests/ -m "not local_credentials" -v` for simplicity.

    The project uses a comprehensive testing strategy with different test categories.
    ```bash
    # Run all tests (includes unit, integration, and e2e tests)
    uv run pytest

    # Run only unit tests (fast, no external dependencies - from src/ directories)
    uv run pytest src/

    # Run all tests except those requiring local credential files
    uv run pytest src/ tests/ -m "not local_credentials"

    # Run only integration tests (requires environment variables or credentials)
    uv run pytest -m integration

    # Run only end-to-end tests (requires credentials)
    uv run pytest -m e2e

    # Run only CircleCI-compatible tests (CI/CD environment)
    uv run pytest -m circleci

    # Run tests with coverage reporting
    uv run pytest --cov=src --cov-report=term-missing
    ```

### Viewing Documentation

This project uses MkDocs for documentation.
```bash
# Start the live-reloading documentation server
uv run mkdocs serve
```
Open your browser to `http://127.0.0.1:8000` to view the site.

## Testing Infrastructure

The project implements a sophisticated testing strategy designed for both local development and CI/CD environments:

### Test Categories

- **Unit Tests** (`src/*/tests/`): Fast, isolated tests with mocked dependencies
- **Integration Tests** (`tests/integration/`): Tests that verify component interactions
- **End-to-End Tests** (`tests/e2e/`): Full application workflow tests
- **CircleCI Tests**: CI/CD-compatible tests that handle missing credentials gracefully
- **Local Credentials Tests**: Tests that require Dropbox credentials in a local `.env` file

### Test Markers

The project uses pytest markers to categorize tests:
```bash
@pytest.mark.unit              # Fast unit tests
@pytest.mark.integration       # Integration tests
@pytest.mark.e2e              # End-to-end tests
@pytest.mark.circleci         # CI/CD compatible
@pytest.mark.local_credentials # Requires local auth files
```

### Authentication in Tests

The testing infrastructure handles different authentication scenarios:
- **Unit Tests**: Never touch Dropbox; OAuth, token storage, and HTTP are mocked
- **Local Development**: Uses `.env` plus the token file written by `uv run python -m dropbox_client_impl login`
- **CI/CD Environment**: Uses the `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET`, and `DROPBOX_REFRESH_TOKEN` environment variables
- **Missing Credentials**: Real-Dropbox tests are skipped; nothing prompts or hangs

## Continuous Integration

The project includes a comprehensive CircleCI configuration (`.circleci/config.yml`) with:

- **All Branches**: Linting, format check, type checking, unit tests, CI-compatible tests, the vertical's conformance suite, and OpenTofu checks
- **`main` and `dev`**: Additional integration tests with real Dropbox API calls
- **`hw2`**: Builds the container image and deploys it to test, then demo, each smoke-checked before it gets traffic ([`docs/release-pipeline.md`](docs/release-pipeline.md))
- **Artifacts**: Coverage reports, test results, and build summaries

See `docs/circleci-setup.md` for detailed CI/CD setup instructions.

## Development Workflow

### Quick Start
1. **Install dependencies**: `uv sync --all-packages --extra dev`
2. **Run tests**: `uv run pytest tests/ -v` or `uv run pytest src/ tests/ -m "not local_credentials" -v`
3. **Check code quality**: `uv run ruff check . && uv run ruff format --check .`
4. **Fix formatting**: `uv run ruff format .`
5. **View documentation**: `uv run mkdocs serve`

### Best Practices
- Run unit tests (`uv run pytest src/`) during development for fast feedback
- Use integration tests (`uv run pytest -m integration`) to verify component interactions
- Run full test suite (`uv run pytest`) before pushing to ensure CI compatibility
- The CircleCI pipeline provides automated validation on every push