# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Run the web server (main entry point for the user)
python server.py

# Run the bot directly via CLI
python src/main.py
python src/main.py --dry-run          # fill forms, never submit
python src/main.py --max 5            # limit to 5 applications
python src/main.py --keywords "Senior Data Scientist"  # single keyword

# Tests (run from D:\sistema_envio_curriculo)
python teste_matcher.py               # Q&A fuzzy matching (8 cases)
python teste_duplicata.py             # duplicate prevention (8 cases)
python teste_select_offline.py        # <select> field handling (offline)
python teste_candidatura.py           # end-to-end dry-run on a real job
python teste_pos_envio.py             # post-submit dialog detection

# LinkedIn DOM inspection (requires logged-in session)
python diagnostico.py                 # inspect job search card selectors
python diagnostico4.py                # find any element via JS text search
python diagnostico5.py                # open Easy Apply modal, dump structure

# Utilities
python analisar_base.py               # find similar Q&A pairs + type issues in respostas.yaml
python analisar_base.py 90            # custom threshold
python migrar_base.py --dry-run       # preview canonical key migration (diff only)
python migrar_base.py --backup        # migrate respostas.yaml to canonical keys + backup
python gerar_icone.py                 # regenerate icon.ico + icon.png in static/
```

## Architecture

Two independent processes communicate via **subprocess IPC**:

```
server.py (FastAPI :8000)                src/main.py (Playwright bot)
  │                                            │
  │── launches subprocess ──────────────────►  │ env: LINKEDIN_BOT_WEB=1
  │◄─ stdout: __MSG__{json}__ENDMSG__ ────────  │ (structured events)
  │── stdin: {json}\n ──────────────────────►  │ (user responses to intervention popups)
  │◄─ WebSocket ──────── browser (index.html)  │
```

`WEB_MODE = os.environ.get("LINKEDIN_BOT_WEB") == "1"` switches all user I/O in `src/` from `input()`/`print()` to `write_web_msg()`/`read_web_response()` (defined in `src/utils.py`). The web server intercepts `__MSG__...__ENDMSG__` lines on stdout; everything else is forwarded as a log message.

**Server restart:** `run.bat` loops the server process and restarts when it exits with code 42. The `/api/restart` endpoint triggers `os._exit(42)` after 0.6 s.

**Graceful stop:** `POST /api/stop` creates `data/.stop_flag`. The bot's main loop checks for this file before starting each new application and breaks if found. `POST /api/force-stop` kills the subprocess immediately.

## Module Responsibilities

| Module | Responsibility |
|--------|---------------|
| `src/busca.py` | Multi-keyword job search with pagination; lazy-scroll; dedup; `_buscar_com_ui()` types keyword in LinkedIn search box first page; `_processar_card_externo()` enqueues non-EA jobs |
| `src/candidatura.py` | Modal navigation; field detection + filling; duplicate checks; auto-submit; post-submit finalization; log-normal delay typing with Bézier mouse curves |
| `src/respostas.py` | Answer resolution: canonical → legacy → fuzzy → ask user; `tem_resposta()`; skips optional fields silently; `__READ_FROM_SCREEN__` token for on-screen fill |
| `src/matcher.py` | Fuzzy Q&A engine; type gate; **time-unit guard** (ano ≠ mês never match regardless of score) |
| `src/greenhouse.py` | Greenhouse handler (new React format + classic); react-select comboboxes via fiber; retry submit with field-error detection; verification code detection; Bézier mouse before submit |
| `src/gupy.py` | Gupy multi-step handler; LinkedIn SSO login; `sem_linkedin_sso=True` for Executar Fila mode |
| `src/fila.py` | Approval/execution queue; `adicionar_url_manual()` with format detection and DB check; domain filter in `listar()` |
| `src/rastreamento.py` | SQLite (`data/aplicadas.db`): exact job_id + similarity-based repost detection with seniority guard |
| `src/utils.py` | WEB_MODE flag; web IPC; `_lognormal()` delays; `mover_mouse_humano()` Bézier curves; `send_screenshot()` (main-thread only, no thread worker); countdown `delay_start`/`delay_end` messages |
| `src/browser.py` | Playwright context; anti-bot fingerprint init script (plugins, WebGL, CDP cleanup, permissions) |

## LinkedIn Selectors (verified June 2026)

LinkedIn migrated to obfuscated CSS classes — **never use class selectors**. Use semantic attributes only.

```python
# Job search cards (busca.py)
SEL_CARD = "li.scaffold-layout__list-item"
# job_id attr: data-occludable-job-id (always present, even lazy-loaded)

# Easy Apply button — it's an <a>, not a <button>, in the new UI
SEL_BTN_CANDIDATURA = "a[aria-label*='andidatura simplificada'], button.jobs-apply-button"
SEL_MODAL = "div.jobs-easy-apply-modal, div[role='dialog']"
SEL_BTN_ENVIAR = "button[aria-label='Enviar candidatura'], button[aria-label='Submit application']"
```

When selectors break: run `python diagnostico4.py` to find the real element via JS text search, then update the constants at the top of the relevant module. Screenshots and HTML snapshots are auto-saved to `logs/` on any failure.

## Key Invariants

**Submission mode is fully automatic** — the bot fills forms and clicks "Enviar candidatura" without waiting for user confirmation. The only interruption is the intervention popup when a screening question has no mapped answer. Mode is set in `config.yaml > candidatura > modo: automatico`. The `dry_run` mode still exists for testing.

**Duplicate prevention** (3 layers in `candidatar_com_page`):
1. `rastreamento.ja_aplicou(job_id)` — exact DB lookup, skips opening the page
2. `_ja_candidatado(page)` — reads native LinkedIn marker after page load ("Candidatura enviada") — **primary**, zero false positives. Uses `MARCADORES_JA_CANDIDATADO` (PT + EN phrases).
3. `rastreamento.ja_aplicou_semelhante(titulo, empresa)` — fuzzy repost detection (`token_set_ratio` ≥ 88 on title, ≥ 90 on company) with seniority guard (junior ≠ senior). Only matches `status = 'enviada'` rows. Disable via `config.yaml > anti_duplicata > por_similaridade_titulo: false`.

**Canonical key storage** — `config/respostas.yaml` stores questions in a **language-neutral canonical form**: `canonicalizar()` in `src/matcher.py` normalizes + applies SINONIMOS (EN→PT) + removes `STOPWORDS_CANONICAL` + deduplicates + sorts tokens. Result: "Are you authorized to work in Brazil?" and "Você tem autorização para trabalhar no Brasil?" both store/lookup under `"autorizacao brasil trabalhar"` (O(1) exact match, no fuzzy needed). Uses `STOPWORDS_CANONICAL` — a separate, more conservative set than `STOPWORDS` (which is for `_nucleo()` fuzzy matching) — to preserve domain words like "anos", "experiencia", "nivel" in keys. The `resolver()` in `src/respostas.py` uses 3 layers: canonical → legacy normalized → fuzzy fallback. To migrate an existing `respostas.yaml` to canonical form, run `python migrar_base.py --backup`.

**Type gate in `src/matcher.py`:** a question inferred as `booleano` (e.g. "Are you comfortable...") will never receive a `numerico` answer (e.g. "8") from the base, even at high similarity. This is the core safety rule of the Q&A system.

**Select placeholders** — the LinkedIn dropdown placeholder `value` is `"Selecionar opção"` (not empty). Detection: `_e_placeholder()` normalizes and checks against `PLACEHOLDERS_DROPDOWN` (PT + EN). Options are extracted *without* the placeholder before being passed to the resolver.

**Curriculum upload** — only uploads if the modal has no pre-existing curriculum card. Checked via DOM markers before the file input is touched.

**Post-submit finalization** — after `btn_enviar.click()`, `_finalizar_pos_envio()` clicks the confirmation dialog ("Sim"/"Concluído"/"Done"), closes modals, and verifies the native "Candidatura enviada" marker. Screenshot saved as `logs/pos_envio_<job_id>.png`.

## Three Execution Buttons (UI)

| Button | CLI flag | What it does |
|--------|----------|--------------|
| **Executar Fila** | `--executar-fila --dominios gupy,greenhouse` | Processes approved queue items for selected domains; does NOT open LinkedIn; Gupy skips LinkedIn SSO (`sem_linkedin_sso=True`) |
| **Executar Busca** | `--buscar-apenas` | Searches LinkedIn, extracts external links, enqueues — no applications |
| **Executar Simp.** | `--apenas-simp` | Searches LinkedIn with `f_AL=true` and applies to Easy Apply jobs only; skips queue processing |

Domain chip selector in UI persists via `localStorage` (also persists mode, max, paralelo).

## Greenhouse Handler Notes

- **New format**: `job-boards.greenhouse.io` uses react-select comboboxes — filled via React fiber (full option list) then scroll fallback
- **Submit retry loop**: up to 4 attempts; after each failure detects `aria-invalid` fields, tries to fill them (3 retries each), asks user if fails
- **On-screen fill**: user can click "Responder na tela" in intervention popup → fills Chrome manually → "Confirmar (ler da tela)" reads `.select__single-value` from DOM
- **Verification code**: detects "código de verificação" / "confirmar que você é uma pessoa" patterns and asks user for the code
- **No confirmation detected**: asks user "A candidatura foi enviada?" — if NO, item stays in queue

## Queue (Fila)

Two queues in `data/fila_aprovacao.yaml`:
- **Fila de Aprovação** (`status: pendente`) — needs manual review
- **Fila de Execução** (`status: aprovado`) — auto-processed by Executar Fila

`POST /api/fila/adicionar-url` validates domain, checks DB for duplicates, routes to correct queue. Supported (Greenhouse, Gupy) → Execução; recognized but unsupported (Lever, Workday…) → Aprovação.

## Anti-Bot Mitigations (browser.py + utils.py)

- Init script masks: `navigator.webdriver`, plugins (3 real entries), mimeTypes, hardwareConcurrency=8, deviceMemory=8, WebGL renderer "Intel Iris", CDP strings, permissions API
- `_lognormal(min, max)` — log-normal delay distribution (human-like, not uniform)
- `mover_mouse_humano(page, x, y)` — quadratic Bézier mouse trajectory before clicks

## Matcher: Time-Unit Guard

Questions with "ano/anos/year" never match candidates with "mes/meses/month" and vice-versa, regardless of fuzzy score. Prevents "Ano da data de término" from matching "Junho" stored under a month key.

## Configuration Files

- `config/config.yaml` — search filters, rate limits, delays, matching threshold, anti-duplicata toggle. Key sections: `busca`, `candidatura` (mode: `automatico` or `dry_run`), `comportamento`, `matching` (threshold: 80), `anti_duplicata`
- `config/perfil.yaml` — user personal data; includes `pretensao_salarial` (fills salary fields automatically across all ATS)
- `config/respostas.yaml` — Q&A knowledge base; grows automatically as user answers new questions; re-serialized via `yaml.dump` on every new entry (not appended)

The web UI at `http://localhost:8000` edits all three files via REST (`/api/config`, `/api/perfil`, `/api/respostas`). Settings tab (Configurações dropdown) contains: Busca, Perfil, Respostas, Automação.

## Adding New Q&A Match Patterns

To extend `src/matcher.py`:
- `SINONIMOS` — add EN↔PT token mappings for canonicalization before scoring
- `PADROES_BOOLEANO` / `PADROES_NUMERICO` — add phrase patterns for type inference
- `STOPWORDS` — add generic words that dilute the "core" comparison (e.g. "conhecimento", "nivel")

After any change, run `python teste_matcher.py` to verify all existing cases still pass.
