# AGENTS.md

Guide for contributors (people and coding agents) working in this repository. Read this first, then follow the links; this file does not repeat what other docs already cover.

**Vertical:** Document Storage · **Provider:** Dropbox · **Language:** Python 3.14 (`uv` workspace; packages other teams install support 3.12+)

## Code map

| Path | Owns | Knows about Dropbox? |
|------|------|----------------------|
| `src/cloud_storage_client_api/` | The contract: abstract `Client` and `File` classes and the `get_client()` factory | No |
| `src/dropbox_client_impl/` | `DropboxClient` (implements `Client`), `DropboxFile` (implements `File`), Dropbox error translation in `errors.py`, OAuth in `auth.py`, `register()` that binds `get_client()` to Dropbox | **Yes, the only package that does** |
| `src/cloud_storage_service/` | The API service. HW2: `Client` operations over HTTP (wiring in `app.py`, routes in `routes.py`, bodies in `models.py`, error format in `errors.py`). HW3: Course Autopilot's API (sign-in, connections, courses, proposals and their execution); it is the only service that writes to a provider | Only through `dropbox_client_impl` (`app.py`, `connectors.py`) |
| `src/course_agent_service/` | The agent service: the model loop and its tools. It reads and proposes through the API service, never writes to a provider | No |
| `src/course_web/` | The interface: server-rendered pages that call only the agent and API services | No |
| `src/course_autopilot_store/` | Course Autopilot's tables, migrations and database access | No |
| `tests/integration/` | Tests against the real Dropbox API (skip without credentials) | Yes |
| `main.py`, `agent_main.py`, `web_main.py` | Entry points: start the API service, the agent service and the interface | No |
| `backup_main.py` | Entry point: backs up the environment's database once, then exits (a Cloud Run job) | No |
| `tests/e2e/` | Starts `main.py` as a separate process | Yes |
| `src/*/tests/` | Fast unit tests for each package (Dropbox SDK mocked) | Mocked only |
| `infra/`, `scripts/` | OpenTofu for Cloud Run, monitoring and secrets; deploy, smoke-check, evaluation and drill scripts | Its secrets and the deploy's Dropbox check |
| `docs/` | MkDocs site: [testing](docs/testing.md), [component layout](docs/component.md), [CI setup](docs/circleci-setup.md), [workflow](docs/workflow.md) | — |

A request flows: HTTP route (`cloud_storage_service`) → `Client` method (contract) → `DropboxClient` → Dropbox SDK → Dropbox, and the response comes back as a `File`, then a JSON response model.

In Course Autopilot (HW3), a student's request flows: interface (`course_web`) → agent service (`course_agent_service`), which reads and proposes through the API service → the student approves on the interface → API service (`cloud_storage_service`) runs the approved changes against the student's own Dropbox, Trello and Google Calendar through each vertical's shared contract. [DESIGN.md](DESIGN.md) traces it in full.

## Architectural constraints

These are boundaries reviewers will check. Don't break them without discussing it in an issue first.

1. **Dropbox types stay inside `dropbox_client_impl`.** The contract and service packages must never import `dropbox`. Wrap SDK metadata in `DropboxFile` before returning it.
2. **Translate provider errors at the boundary.** `DropboxClient` turns Dropbox errors into the built-in exceptions documented on the `Client` method (`FileNotFoundError`, `FileExistsError`, `ValueError`). The service maps those to HTTP status codes. Never let an `ApiError` decide the HTTP response directly.
3. **Code depends on the contract, not the implementation.** Use `cloud_storage_client_api.get_client()`; importing `dropbox_client_impl` registers the Dropbox implementation. Each HW3 vertical is used through its shared contract (`cloud_storage_api`, Team 4's `issue_tracker_contract`, Team 5's `calendar_contract`). In the service, only three modules name an implementation:
   - `build_storage_client()` in `app.py`: the service's own Dropbox;
   - `verticals.py`: the issue tracker and calendar of the service's shared test accounts, chosen by `ISSUE_TRACKER_IMPL` and `CALENDAR_IMPL`;
   - `connectors.py`: each signed-in user's own Dropbox, Trello and Google Calendar.

   Routes get clients through dependencies (`get_storage_client`, `get_document_storage`, `get_issue_tracker`, `get_calendar`, and the per-user `UserStorage`, `UserIssues` and `UserCalendar`) so tests can override them.
4. **Credentials come only from `dropbox_client_impl.auth`.** No other module reads tokens or environment variables for Dropbox.
5. **Keep the public contract stable.** Changing a `Client` method signature or an HTTP request/response shape is a contract change: open an issue, agree on it as a team, and update docs and tests in the same PR.
6. **Only add what's needed now.** No speculative abstractions, retries, or features beyond the current level of the spec.

## Setup and checks

Full setup (installing `uv`, creating the Dropbox app, OAuth login) is in the [README](README.md#project-setup). The short version:

```bash
uv sync --all-packages --extra dev               # install everything from uv.lock
uv run python -m dropbox_client_impl login       # one-time Dropbox OAuth login
uv run uvicorn cloud_storage_service.app:app --reload   # start the service (Swagger UI at /docs)
```

Run these before every push; CI runs the same checks:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src tests
uv run pytest src/ tests/ -m "not local_credentials"
```

## Test boundaries

See [docs/testing.md](docs/testing.md) for markers and commands.

- **Unit tests (`src/*/tests/`)** must not touch the network or need credentials. Mock `client.dbx` for the Dropbox client, and override `get_storage_client` with the in-memory `FakeStorageClient` from `tests/fakes.py` for HTTP routes. Coverage must stay at or above 85%.
- **Integration tests (`tests/integration/`)** hit real Dropbox. Skip them when no credentials are available, and create and delete everything inside a uniquely named scratch folder so the account is left unchanged.
- Test public behaviour (HTTP status codes and response bodies, `File` fields, raised exceptions), not private helpers.

## Contribution rules

The full process is in [docs/workflow.md](docs/workflow.md). In short:

- Every change starts from a GitHub issue with an owner.
- Branch from `dev` as `<name>-<feature>` (e.g. `shreyas-update-apis`), and open a PR into `dev` using the PR template, linking the issue (`Closes #N`).
- At least one teammate other than the author reviews and approves before merging. CI must be green.
- Keep PRs focused: one feature, its tests and its docs. No unrelated edits.
- Never commit secrets: `.env`, `.dropbox_token.json` and tokens stay local (they are gitignored).
- Remove unused code and dependencies. Add a dependency only with a stated reason in the PR.
- Say in the PR description when code was generated with an AI tool. The author still owns, understands and verifies every line.

## Notes for coding agents

- Make bounded changes with a clear acceptance criterion (usually an issue); don't refactor outside its scope.
- Verify claims about Dropbox behaviour against the [Dropbox API docs](https://www.dropbox.com/developers/documentation/http/documentation) or an integration test, not memory.
- Run the full check list above and report any failures honestly instead of skipping or weakening checks.
- Never print, log or commit tokens, and never create, move or delete Git tags or releases unless asked.
