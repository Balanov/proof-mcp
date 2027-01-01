# proof-mcp

**Код возврата 0 не является доказательством.** MCP-сервер, который даёт вашему агенту способность доказать свою работу.

<a href="https://raw.githubusercontent.com/Balanov/proof-mcp/main/docs/readme/the-100-test.svg?inline=1"><img width="100%" src="https://raw.githubusercontent.com/Balanov/proof-mcp/main/docs/readme/the-100-test.svg?inline=1" alt="Тест с ошибкой не запустился. Node вернул 0. Повторная проверка того же отчёта выявила пропуск."></a>

<details>
<summary><strong>Что запустилось на самом деле? Развернуть пять проверок</strong></summary>

| Этап | Запущено тестов | Код Node | Минимум | `proven` |
|---|---:|---:|---:|:---:|
| Node не нашёл `shipping.check.cjs` | 0 | 0 | 1 | false |
| Запустился только тест для $101 | 1 | 0 | 1 | true |
| Проверили тот же отчёт повторно | 1 | 0 | 2 | false |
| Переименовали в `shipping.test.cjs` | 2 | 1 | 2 | false |
| Заменили `subtotal > 100` на `subtotal >= 100` | 2 | 0 | 2 | true |

При запуске по имени тест на $100 падает. При повторной проверке одного сохранённого теста вердикт остался `success`, но результат стал `proven: false`. Мы сохранили стандартные проверки и подняли только `tests_ran.params.min`. Количество не доказывает, какие именно тесты прошли.

</details>

[![CI](https://github.com/Balanov/proof-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Balanov/proof-mcp/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Balanov/proof-mcp)](https://github.com/Balanov/proof-mcp/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Balanov/proof-mcp?style=social)](https://github.com/Balanov/proof-mcp)

[English](README.md) · [Русский](README_RU.md)

**Проблема.** Агент запускает тесты, видит код возврата 0 и сообщает, что задача выполнена. Иногда не запустился ни один тест. Иногда в теле ответа написано 500. Иногда вывод обрезан, и ошибка ушла вместе с обрезанным куском. Код возврата — самый слабый сигнал, который даёт команда.

**Что вы получаете.**

- `proof_run` запускает команду, смотрит, что произошло на самом деле, и отвечает `proven: false`, пока доказательства не подтверждают утверждение.
- Детерминированные правила для инструментов, которыми вы уже пользуетесь, и локальная модель 197 КБ для всего остального. Без API-ключа, без сети.
- Ворота приёмки, которые вы описываете сами: количество тестов, ожидаемый текст, файлы на диске, отсутствие секретов в выводе.
- Hash-chained запись каждого запуска, подписанная при наличии ключа, проверяемая офлайн.
- stdio и Streamable HTTP, stateless-ревизия 2026-07-28 и старый handshake.

## Что он ловит

```text
A test suite with no tests in it
  $ python run_tests.py
  exit code 0   verdict unknown   decided by rules:zero-tests
  reason: zero tests ran
  gate verdict-success: verdict is unknown, expected one of ['success']
  proven: False   receipt badd96b99ec41073

The same suite with one passing test
  $ python run_tests.py
  exit code 0   verdict success   decided by model
  proven: True   receipt 5a157005988893a9

A deploy script whose output says 500
  $ python deploy.py
  exit code 0   verdict failure   decided by model+rules:http-5xx
  reason: server error status in output
  gate verdict-success: verdict is failure, expected one of ['success']
  gate no-server-errors: server error status in output: 'HTTP/1.1 500'
  proven: False   receipt 5277a3fcda44e862

Evidence chain: 3 records, verified: True
```

Это вывод `python examples/demo.py` без правок.

## Измерено

| Измерение | Результат |
|---|---|
| Оценка исхода, 192 записи из 48 семейств инструментов | точность 96,9%, macro-F1 0,969 |
| Те же записи, только модель | 93,8%, 0,937 |
| Те же записи, только код возврата | 47,9%, 0,319 |
| Отказ на «зелёных, но сломанных» запусках, 17 сценариев | 17 из 17 |
| Те же сценарии, проверка по коду возврата | 0 из 17 |
| Отказ на чистых запусках, 10 сценариев | 0 из 10 |

«Зелёный, но сломанный» означает, что команда завершилась с кодом 0, не сделав работу: ноль тестов, все тесты пропущены, нет вывода, 500 в теле ответа, traceback в stderr, обрезанный вывод, упавший тест, скрытый обёрткой, сообщённое расхождение.

Проверьте сами: `python -m proof_mcp bench` пишет `bench/results.json`.

### Реальные инструменты

Тот же вопрос на реальных запусках: unittest из Python, тестовый раннер Node, тулчейн Go и локальный HTTP-сервер, с `|| exit 0` там, где пайплайн проглатывает код возврата. На каждый запуск отвечают четыре проверки.

| Проверка | Отказ на «зелёных, но сломанных» (9) | Ложные тревоги на чистых (8) |
|---|---|---|
| код возврата | 0 из 9 | 0 из 8 |
| grep на fail, error, panic, traceback | 5 из 9 | 1 из 8 |
| только verdict-tiny | 5 из 9 | 3 из 8 |
| proof-mcp | 9 из 9 | 0 из 8 |

Накладные расходы на запуск: медиана 0,6 мс, p95 3,4 мс, Windows 11, Python 3.14. Повторить: `python -m proof_mcp bench --real`.

Два ограничения этих чисел. 192 записи синтетические (held-out набор verdict-tiny, CC0). 27 сценариев запускают Python-сниппеты, которые воспроизводят точный вывод и код возврата инструмента, а командной строкой считается строка реального инструмента, поэтому они измеряют правила и ворота, а не сами инструменты. Правила написаны после первого прогона бенчмарка, который дал 88% на сценариях и 72,9% на held-out наборе; held-out набор и не даёт правилам подстроиться только под сценарии. Реальные запуски: девять сломанных и восемь чистых команд на одной машине (Windows 11, Python 3.14, Node 26, Go 1.27).

## Попробовать онлайн

[![Balanov/proof-mcp MCP server](https://glama.ai/mcp/servers/Balanov/proof-mcp/badges/score.svg)](https://glama.ai/mcp/servers/Balanov/proof-mcp)

В [листинге Glama](https://glama.ai/mcp/servers/Balanov/proof-mcp) видны инструменты и оценка качества, а сервер можно проверить онлайн через MCP Inspector до установки.

## Установка

```sh
pipx install proof-mcp        # изолированный CLI и сервер
uvx proof-mcp serve           # разовый запуск
pip install proof-mcp
```

Из исходников:

```sh
git clone https://github.com/Balanov/proof-mcp.git
cd proof-mcp
python -m pip install -e .
python -m unittest discover -s tests
```

## Подключение к агенту

Claude Code:

```sh
claude mcp add proof -- proof-mcp serve
```

Codex, в `~/.codex/config.toml`:

```toml
[mcp_servers.proof]
command = "proof-mcp"
args = ["serve"]
```

Любой другой MCP-клиент:

```json
{
  "mcpServers": {
    "proof": { "command": "proof-mcp", "args": ["serve"] }
  }
}
```

По HTTP, для клиентов, которые не умеют запускать процесс:

```sh
PROOF_MCP_TOKEN=$(openssl rand -hex 16) proof-mcp serve --http --port 8765
```

Токен обязателен, если сервер слушает не loopback-интерфейс, потому что `proof_run` выполняет команды.

## Инструменты

| Инструмент | Что делает |
|---|---|
| `proof_run` | Запускает команду, оценивает исход, проверяет ворота, сохраняет доказательства. |
| `proof_check` | Проверяет сохранённый запуск по новым воротам, ничего не запуская заново. |
| `proof_diff` | Сравнивает два запуска. Отмечает вывод, который сжался при том же вердикте. |
| `proof_history` | Список последних запусков с вердиктом и статусом доказательства. |
| `proof_verify` | Пересчитывает цепочку хэшей, проверяет подписи и неизменность артефактов. |
| `proof_export` | Экспортирует запуск в виде пакета для передачи, секреты редактируются. |

Полные схемы и примеры ответов: [docs/TOOLS.md](docs/TOOLS.md).

## Ворота

Ворота — это одно проверяемое утверждение о запуске. `proven` истинно, только если пройдены все блокирующие ворота; ворота, которые не удалось вычислить, считаются проваленными.

По умолчанию, все блокирующие:

- вердикт `success`
- код возврата 0
- команда вывела хоть что-то
- в выводе нет маркеров ошибок
- в выводе нет статуса 5xx
- вывод полный
- для тестовых команд: запустился хотя бы один тест

Свои ворота: `verdict_is`, `exit_code_is`, `output_contains`, `output_not_contains`, `output_matches`, `output_not_empty`, `tests_ran`, `no_error_markers`, `no_server_errors`, `output_not_truncated`, `no_secrets`, `duration_ms_max`, `stdout_bytes_min`, `file_exists`.

```json
[
  { "id": "tests-ran", "kind": "tests_ran", "params": { "min": 1 } },
  { "id": "report-written", "kind": "file_exists", "params": { "path": "report.json" } }
]
```

## Как принимается решение

Сначала работают правила: ни одного теста, нечего было делать, сообщённое расхождение, статус 5xx, маркер ошибки, обрезанный вывод, сообщённые падения, тесты прошли, явная фраза об успехе. Правило, которое нашло проблему, не выбирает между `failure`, `blocked` и `unknown`. Это делает модель, а правило только накладывает вето на `success`.

Модель — [verdict-tiny](https://github.com/Balanov/verdict), 197 КБ, работает локально. Если она не загрузилась, вердикт `unknown` и ничего не доказано.

Подробности: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Доказательства

Каждый запуск попадает в `.proof/` в рабочем каталоге (или в `$PROOF_MCP_HOME`):

```text
.proof/
  runs/<run_id>/meta.json     запуск, вердикт, результаты ворот
  runs/<run_id>/stdout.txt    вывод, как он был
  runs/<run_id>/stderr.txt
  chain.jsonl                 одна hash-chained запись на запуск
```

Каждая запись фиксирует предыдущую, поэтому удаление, перестановка или правка записи рвёт цепочку. С `PROOF_MCP_KEY` каждая запись дополнительно подписывается HMAC-SHA256. `proof-mcp verify` проверяет цепочку, подписи и артефакты; `proof-mcp export <run_id>` собирает пакет для передачи другому человеку, с редактированием секретов.

Сырой вывод в `.proof/` не редактируется. Добавьте `.proof/` в `.gitignore` (в этом репозитории он уже есть).

## Чего он не делает

- Не пишет тесты, не управляет браузером и не заменяет CI.
- Не изолирует команду. Она выполняется с вашими правами, как в вашем shell.
- Вердикт совещательный. Что доказано, решают ворота.
- Модель обучена на синтетических шаблонах из 68 семейств команд. Правила покрывают частые инструменты; незнакомый вывод уходит модели.
- При воротах по умолчанию команда, которая ничего не печатает, не считается доказанной, даже если она сделала своё дело.

## Разработка

```sh
python -m unittest discover -s tests -v
python -m proof_mcp bench --real --out bench/results.json
python examples/demo.py
```

## Лицензия

MIT. proof-mcp зависит от [verdict-tiny](https://github.com/Balanov/verdict) (Apache-2.0) и [mcp-attest](https://github.com/Balanov/mcp-attest) (MIT).

**Следите.** [Поставьте звезду](https://github.com/Balanov/proof-mcp), если сервер уберёг вас от зелёной лжи · [Релизы](https://github.com/Balanov/proof-mcp/releases) · [Changelog](CHANGELOG.md)