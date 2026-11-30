# Ручные live-проверки (выполняет пользователь)

Агент не создаёт/удаляет снапшоты btrfs и не трогает загрузчик — эти команды
намеренно закрыты в `opencode.json`. Ниже — что прогнать на живом хосте.

## 6.1 btrfs-снапшот на запуске (хост: `/` = btrfs)

```bash
# 1. каталог снапшотов (один раз)
sudo mkdir -p /.snapshots/aimerge

# 2. имитация защиты (эмуляция того, что делает aimerge при tier<=4 в очереди):
sudo btrfs subvolume snapshot -r / /.snapshots/aimerge/manual-test
sudo btrfs subvolume list /.snapshots/aimerge   # должен показать manual-test
sudo btrfs subvolume delete /.snapshots/aimerge/manual-test

# 3. сквозной прогон (малый план с tier<=4, отказ в подтверждении мерджа):
sudo aimerge -a sys-apps/baselayout
#   → до строки Proceed: stdout должен показать tier-digest;
#   → после "Proceed? n" — ничего не мёржится, снапшот остаётся;
#   → проверить: sudo btrfs subvolume list /.snapshots/aimerge
#     и удалить осиротевший: sudo btrfs subvolume delete /.snapshots/aimerge/<run-id>
```

## 14.2 Полный live-сценарий (после группы 14)

- `aimerge -av` (кластерный `-a`): в фазе плана emerge НЕ должен печатать свой
  «Would you like to merge these packages?» — вопрос задаёт только aimerge; ответ `n` → abort, rc=0.
  (регрессия: до фикса `-av` не распознавался как `--ask` и уходил в passthrough)
- `aimerge <атом> -pv` с гарантированным конфликтом (slot-conflict/masked): rc≠0 и stderr содержит
  «aimerge: incident -> consulting agent» + предложение агента. (регрессия: до фикса план-фол
  сохранялся молча, `_maybe_agent` исключал класс plan-failed)
- (факультативно, lenient-emerge-decoding) `LC_ALL=C` и пакет/файл с не-UTF-8 именем в выводе
  emerge: aimerge НЕ падает с UnicodeDecodeError — недекодируемые байты печатаются как
  `�` (символ замены) и прогон доходит до штатного rc.
- (split-emerge-stderr) `aimerge -av 2>/dev/null` — в stdout нет строк, которые portage писал
  в stderr (например, предупреждений масок); `aimerge -av 1>/dev/null` — те же сообщения
  видны в stderr без изменений (до фикса весь stderr emerge лился в stdout).

## Интерактивные вопросы оператора (interactive-incident-dialogue, выполняет пользователь)

Нужен настроенный `endpoint` и настоящий терминал (stdin — TTY, без редиректа).

```bash
# 1. основной сценарий: реальная поломка world на живом хосте, ответить на один вопрос
sudo aimerge -uDN @world
#   → при сбое агент, если фактов не хватает, печатает в stderr вопрос
#     (question-цвет) и пронумерованные варианты с последствиями (блок решений:
#     баннер «── decisions», жёлтое тело, зелёные цифры — см.
#     highlight-decisions-and-findings);
#   → строка выбора «[1..n] choose, [c] own text, [q] quit: » — bold yellow;
#   → набранный ответ эхом печатается «> ...» и попадает в proposal модели;
#   → во время ожидания ввода ничего не выполняется: emerge не запускается,
#     мерж и запись состояния не происходят.

# 2. гарантированные выходы — зависнуть невозможно:
#   → «q»/Enter/Ctrl+D → «(no answer)», опрос закрыт до конца запуска,
#     новых вопросов нет, proposal завершается секцией «ASSUMPTIONS:».

# 3. тихие режимы — вопросов нет вовсе, stdin не читается (даже на TTY):
aimerge -p <сбойный-атом>
aimerge --noninteractive <атом>
aimerge <атом> < /dev/null
#   → в stderr нет строки выбора; proposal заканчивается секцией «ASSUMPTIONS:»
```

## Стенд оверлея (группа 11, тесты test_overlay_live.py)

Требуются на машине (пересоздаются инструментом/тестами при необходимости,
в этой сессии репозитории удалены):
- `/etc/portage/repos.conf/aimerge-test.conf` (prio 99) и `aimerge-test-base.conf` (prio 50)
- `/var/db/repos/aimerge-test{,-base}` (sheridan:portage) c `profiles/repo_name`,
  `metadata/layout.conf` (masters=gentoo), `profiles/categories` (`ea-test`)
- dummy `ea-test/foo-1.0` в обоих, Manifest генерирует `overlay.write_manifest`
- реестр `/var/db/repos/aimerge-test/registry.json` (journal_id `live-11.2`)

Проверка: `ACCEPT_KEYWORDS="~amd64" emerge -p -v "=ea-test/foo-1.0"` →
`[ebuild N ] ea-test/foo-1.0::aimerge-test`.

## Установка из ebuild (add-gentoo-ebuild, выполняет пользователь)

Оверлей настроен по README («Установка (Gentoo, личный оверлей)»).

```bash
# фактическая установка (live-ebuild, ~1-2 мин на git clone)
sudo emerge -1av app-portage/aimerge
#   → в конце вывода pkg_postinst: сообщение про созданный/нетронутый
#     /etc/portage/aimerge.json и опциональные инструменты

# конфиг по умолчанию создан при первой установке
ls -l /etc/portage/aimerge.json
#   → -rw------- root root (reinstall существующий конфиг не затирает)

# CLI работает из корня ФС (вне checkout)
cd / && aimerge --version
#   → версия aimerge рядом с версией Portage

# prompt-правила резолвятся из /usr/share/aimerge/prompts
# (ABI пакета = PYTHON_SINGLE_TARGET, не обязательно eselect-python по умолчанию)
cd / && python3.13 -c "from aimerge.prompts import load_rules; print(len(load_rules()))"
#   → число > 0 (2402 на текущих правилах)
```

## План-фаза: LLM-сводка (llm-plan-enrichment, выполняет пользователь)

```bash
# 1) с активным endpoint в /etc/portage/aimerge.json
aimerge -p app-editors/vim
#   → после строк «aimerge plan digest:» идёт блок «llm summary:» (2–5 строк,
#     plain text, раскрашен как LLM-вывод); числа дайджеста не изменились
# 2) без endpoint (временно endpoint="")
aimerge -p app-editors/vim
#   → только детерминированный дайджест, «llm summary:» нет, выход 0
# 3) endpoint указывает на нездоровый сервер (например, порт закрыт)
aimerge -p app-editors/vim
#   → как в (2): сводка молча отсутствует, план-фаза не сломана, выход 0
```

## Авто-changelog-дайджест (auto-changelog-digest, выполняет пользователь)

```bash
# 1) выключенная опция (default): ключа changelog_digest нет в конфиге
aimerge --noninteractive -a =app-misc/small-1.0   # или другой быстрой сборке
#   → после прогона «run digest:» нет, «changelog digest» нет, сетевых обращений нет
# 2) включённая опция с рабочим endpoint
#    в /etc/portage/aimerge.json: "changelog_digest": true
aimerge --noninteractive -a =app-misc/small-1.0
#   → в stderr «aimerge changelog digest:» (LLM-блок), в отчёте
#     /var/lib/aimerge/runs/<id>.json поле "changelog" непустое
# 3) endpoint неработоспособен/пустой при включённой опции
#   → raw-перечень «changelog digest (raw):» или warning «changelog digest skipped»,
#     код возврата прогона не меняется

## Префлайт обычного запуска (plan-before-plain-merge, выполняет пользователь)

```bash
# 1) rest-tier без флагов: план-фаза видна, stdout чист
aimerge app-misc/small        # обычный запуск, подтвердить [Yes/No] у emerge
#   → в stderr: «aimerge plan digest:», info о точке («rest-tier ...» или пусто),
#     в stdout — только дословный вывод emerge (в т.ч. штатный вопрос [Yes/No])
#   → «These are the packages...» ровно один раз: план строится из того же
#     pretend-вывода (avoid-double-resolve-in-plan)
# 2) tier<=4 без флагов: точка создаётся ДО подтверждения
sudo aimerge --ask sys-apps/critical   # для сравнения с -a
sudo aimerge sys-apps/critical         # без -a: сначала строка снапшота/архива,
#   затем штатный вопрос emerge; при ответе No снапшот удаляется сразу
# 3) мир при недоступном плане (например, битый атом в команде):
aimerge --noninteractive =nonexistent/nope
#   → rc != 0, «plan-failed» в отчёте, merge не запускался

## Гейт автономности (wire-autonomy-gate)

```bash
# 1) rest-tier в неинтерактиве — пуск + строка решения в аудите
aimerge --noninteractive app-misc/small
sudo tail -1 /var/log/aimerge/decisions.log   # decision=apply, tiers=[5]

# 2) tier 1–4 в неинтерактиве — отказ ДО мутаций
sudo aimerge --noninteractive sys-apps/critical
#   → rc 7, «autonomy gate: merge blocked», emerge не стартовал,
#     созданная точка вычищена, decision=denied в аудите

# 3) тот же tier 1 с флагом ответственности — пуск с обоснованием
sudo aimerge --noninteractive --i-understand-the-risks sys-apps/critical
# 4) интерактив: вердикт ASK печатается, поведение как раньше (вопрос emerge)
```

## Канал отката (wire-rollback-channel)

```bash
# 1) режим восстановления: список + выбор + подтверждение
sudo aimerge --rollback
#   → таблица точек (run-id, дата, kind, пакеты), вопрос, разбор последствий,
#     «restored N file(s) ...» для архива; для btrfs-снайма — пошаговая
#     инструкция, снапшот НЕ удалён, система не изменена
# 2) после сбоя tier≤4 в интерактиве: сразу после инцидента — вопрос отката;
#     «n» → артефакты сохранены; в --noninteractive — подсказка --rollback
# 3) sudo aimerge --noninteractive --rollback  → отказ + ручная инструкция, rc 5
```

## Петля починки после сбоя (wire-agent-apply-loop)

```bash
# 1) интерактив: реальный сбой merge (например, снятый пакет с удалённого зеркала)
sudo aimerge --ask category/pkg
#   → после сбоя: proposal агента + «consent gate» с пронумерованными вариантами;
#     «1» → «applied repair variant [retry], retrying emerge» в stderr и повтор
#     emerge; «q» → «consent gate: quit — system untouched», rc = коду сбоя emerge

# 2) rest-tier в неинтерактиве — применение без вопроса
sudo aimerge --noninteractive app-misc/small   # при воспроизводимом сбое merge
#   → «autonomy matrix: --noninteractive: rest-tier ...» + «applied repair variant»,
#     строка decision в /var/log/aimerge/decisions.log

# 3) tier 1–4 без флага — отказ, система не тронута
sudo aimerge --noninteractive sys-apps/critical
#   → «consent gate: auto-repair refused at tiers ...», предложение в выводе,
#     emerge не повторялся, rc = коду сбоя

# 4) лимит циклов: два неудачных повтора подряд
#   → «agent loop: repair limit (2 apply->retry cycles) reached; showing the
#     final report only», третий цикл агента не запускается, rc последнего сбоя;
#     в /var/lib/aimerge/runs/<id>.json поле "repair" с обеими попытками

# 5) без endpoint в конфиге петля не включается вовсе: после сбоя нет ни
#    «consent gate», ни вопросов — только proposal/отчёт как раньше
```

## Журнал решений (wire-journal-writer, выполняет пользователь)

```bash
# 1) успешное применение фикса (повтор emerge отработал rc=0) — ровно одна запись
sudo tail -1 /var/log/aimerge/journal.jsonl
#   → JSON со solution/actions, "verified_by": "retry-exit-0", run_id прогона;
#     запись появляется и на rest-tier ветке, и на интерактивной

# 2) неудачный повтор — записи в журнале нет (только верифицированные фиксы)

# 3) дедуп прецедентов: повторить тот же сбой (отпечаток stderr+класса совпадает)
#   → в запросе модели секция «SUCCESSFUL PRECEDENT ... reuse of a
#     successful precedent»; в stderr-эхо промпта она видна при -v

# 4) unwritable журнал (chmod 000 /var/log/aimerge/journal.jsonl):
#   → «journal write failed: ... — run unaffected» в stderr, применение и
#     повтор emerge не тронуты, rc не изменён
```

## Исчерпание лимита агентом (handle-agent-limit-exhaustion, выполняет пользователь)

```bash
# 1) интерактив, усечение по токенам (маленький max_tokens или очень длинный лог):
sudo aimerge --ask category/pkg
#   → вопрос через штатный канал опроса: «продолжить разбор / свернуть разбор /
#     завершить»; «продолжить» — разбор с точки остановки (фрагмент помечен
#     как незавершённый), увеличенный бюджет раундов; второй раз за разбор
#     вопрос не задаётся никогда

# 2) «свернуть разбор» → итог из накопленного; нераспознанный ответ / EOF / [q]
#    трактуются как «завершить»: фрагмент с пометкой
#    «[answer truncated at the token limit — unfinished fragment, not a
#    final conclusion]» + детерминированные варианты

# 3) неинтерактив:
sudo aimerge --noninteractive --i-understand-the-risks category/pkg
#   → вопросов нет; «agent limit exhausted (tokens|rounds): ...» в stderr;
#     sudo tail -1 /var/log/aimerge/decisions.log → "kind": "agent-limit",
#     "decision": "finish", reason, incident_class, run_id;
#     rc = коду сбоя emerge (не изменён)

# 4) усечённые по лимиту вызовы инструментов НЕ исполняются: в stderr-эхо нет
#    ни одной команды из обрезанного tool-call

# 5) прочий сбой агента (выключить endpoint) — как раньше: «agent unavailable»
#    или «agent stopped: ...», строки «agent limit exhausted» нет
```

## Строки активности и дампы (-v) (add-progress-logging, выполняет пользователь)

```bash
# 1) анонсы по умолчанию (без -v):
sudo aimerge -p app-editors/vim
#   → в stderr видны «aimerge: running: emerge ...» (полный argv) и
#     «aimerge: sending request to LLM (model=..., N messages, tools=...)»
#     до появления LLM-сводки; тел запросов в выводе НЕТ

# 2) детализация при -v (человекочитаемый дамп запроса):
sudo aimerge -pv app-editors/vim 2>/tmp/verbose.log
#   → в /tmp/verbose.log блок дампа: первая строка «aimerge: request:
#     model=... temperature=... messages=N tools=M body=X chars», затем по строке
#     на сообщение «aimerge:   [n] роль · N chars: превью», tool-call'ы вида
#     «tool_calls: имя(key=value)», список инструментов «tool[i/M] имя — описание»;
#     длинное поле срезано плашкой «…[capped, N chars total]», переполненный блок —
#     плашкой «dump truncated: shown X of Y lines»; рядом «LLM answered in X.Xs
#     (finish=...)»; emerge получил -v без изменений (его вывод не сломан)
#   → сериализованного JSON в дампе нет: ни «request payload:», ни фигурных скобок
grep -c 'request payload:' /tmp/verbose.log    # 0
grep -c '[{}]' /tmp/verbose.log                # 0 строк с JSON-фигурными скобками

# 3) секрет не утекает: при api_key в конфиге ни в одном дампе stderr нет ни
#    значения ключа (сравни с literal из конфига), ни заголовка Authorization;
#    вместо значения — плашка «***», размеры в «N chars» считаются по исходному тексту
grep -F "$(python -c 'import json;print(json.load(open("/etc/aimerge.json"))["api_key"])')" \
    /tmp/verbose.log                            # пусто

# 4) stdout не тронут: sudo aimerge -p app-editors/vim 1>/tmp/out.txt 2>/dev/null
#    → в /tmp/out.txt только вывод emerge, строк «aimerge: running:» нет

# 5) tool-call'и агента (сбойный атом, разбор): до каждого инструмента строка
#    «aimerge: tool: <имя>(<аргументы>)», длинные аргументы срезаны плашкой
```

## Живой вывод LLM при -v (stream-llm-output-live, выполняет пользователь)

```bash
# 1) инкрементальный показ под -v:
sudo aimerge -pv app-editors/vim
#   → рассуждения («[reasoning] ...», тусклый цвет) появляются по мере генерации,
#     затем основной текст — целыми строками; строка «LLM answered in X.Xs
#     (finish=...)» выходит ПОСЛЕ всего текста ответа и ровно одна за вызов
#     (при usage эндпоинта — с плашкой [tokens N+M])

# 2) без -v стриминга нет: запрос однократный, вывод появляется целиком:
sudo aimerge -p app-editors/vim 2>/tmp/quiet.log
#   → в /tmp/quiet.log нет ни предупреждений про stream, ни «[reasoning]»

# 3) --ask под -v — каждый ход модели ровно один раз:
sudo aimerge -a app-editors/vim -v
#   → текст каждого хода (рассуждения, ответ, tool-вызовы) напечатан один раз;
#     финальный блок «agent proposal:» содержит пометку
#     «(the proposal was shown live above)» и НЕ дублирует текст

# 4) QUESTION-строка в потоке окрашена целиком (TTY, не pipe):
#   → строка, начинающаяся с «QUESTION:», целиком в question-цвете, несмотря на
#     доставку фрагментами; в pipe (2>/tmp/x) те же тексты без escape-кодов

# 5) эндпоинт без поддержки потока (подставить временный endpoint, отдающий
#    обычный JSON на stream:true):
sudo aimerge -pv app-editors/vim 2>/tmp/fallback.log
#   → ОДНО предупреждение «...; single request instead», ответ показан как
#     раньше, прогон продолжен; в дампе запроса повтор без «stream»
#   → при обрыве потока ПОСЛЕ первого показанного фрагмента — ошибка
#     «LLM request failed», без повтора и без задвоенного текста на экране

# 6) коды выхода и вывод emerge не изменились: см. базовые секции выше
#    (passthrough stdout, rc) — поведение идентично прогону до изменения
```

## Язык ответов LLM (fix-llm-response-language, выполняет пользователь)

```bash
# 1) в конфиге {"language": "ru"} (или LANG=ru_RU.UTF-8 при language: auto):
sudo aimerge -p app-editors/vim
#   → LLM-сводка дайджеста плана по-русски; ключевые слова tier/findings — нет

sudo aimerge --ask category/pkg   # инцидент: proposal агента по-русски

# 2) структурные ответы не разъезжаются: при language: ru разбор etc-update и
#    анализ consent-меню печатают human-поля (reason/comment) по-русски, а
#    JSON-ключи/коды (keep-current/merge, ключи вариантов) работают как прежде

# 3) "language": "en" — весь LLM-вывод на английском;
#    "language": "xx" — директива использует значение как есть
```

## Рассуждения при -v на каждом вызове (fix-verbose-thinking-output, выполняет пользователь)

```bash
# 1) сводка дайджеста:
sudo aimerge -pv app-editors/vim 2>/tmp/p.log
#   → в /tmp/p.log строка «[reasoning] ...» до/рядом с llm summary (endpoint
#     отдаёт reasoning_content по умолчанию)
sudo aimerge -p app-editors/vim 2>/tmp/q.log
#   → «[reasoning]» в /tmp/q.log НЕТ

# 2) agent-петля (сбойный атом, интерактив): каждое рассуждение модели
#    напечатано ровно один раз за ход — дублей «[reasoning]» подряд быть не должно:
sudo aimerge --ask category/pkg 2>/tmp/agent.log
grep -c '\[reasoning\]' /tmp/agent.log   # совпадает с числом ответов модели

# 3) прочие прямые вызовы при -v: consent-анализ (свободный текст в меню),
#    etc-update-сверка, changelog-дайджест — везде «[reasoning]» появляется
#    в stderr; без -v тишина; в pipe цвет не просачивается
```

## Язык вопросов оператору (localize-llm-questions, выполняет пользователь)

```bash
# 1) в конфиге {"language": "ru"} и интерактив с реальным сбоем:
sudo aimerge --ask category/pkg
#   → вопрос агента (question), варианты (label) и последствия (consequences)
#     на русском; служебная строка выбора «[1..n] choose, [c] own text, [q] quit: »
#     и все анонсы aimerge остаются на английском
#   → набранный русский/английский ответ работает как прежде (ключи схем
#     не переводятся, whitelist-ключи не зависят от языка)

# 2) {"language": "en"} — вопросы на английском; дампы запросов при -v
#    (блок «request: ...») совпадают с таковыми до изменения:
#    в описании ask_operator нет никакой языковой плашки
sudo aimerge --ask category/pkg -v 2>/tmp/ask.log
grep -o 'tool_calls: ask_operator' /tmp/ask.log | head -1        # вызов виден по имени
grep -o 'tool\[.*ask_operator — Ask the[^·]*' /tmp/ask.log | head -1  # хвост без плашки

# 3) неинтерактив (--noninteractive, pipe): вопросов нет вообще, список
#    инструментов без ask_operator — язык ни на что не влияет
```

## Правка package.* на каталожной раскладке (fix-package-edit-directory-target, выполняет пользователь)

Хост с `/etc/portage/package.accept_keywords/` как каталогом (штатная раскладка
Gentoo) — на нём раньше был `IsADirectoryError` после согласия оператора.

```bash
# 0) раскладка видна (каталог, а не файл):
ls -la /etc/portage/package.accept_keywords | head

# 1) интерактивный прогон с гарантированно masked-находкой (в файле категории
#    нужной строки нет):
sudo aimerge app-container/edk2-bin
#   → в consent-меню пункт «add '=app-container/edk2-bin-<v> ~amd64' to
#     package.accept_keywords/app-container and re-plan» — путь с категорией,
#     а не просто «package.accept_keywords», и та же цель в строке «undo: …»
#   → выбор пункта: в stderr «aimerge: editing
#     /etc/portage/package.accept_keywords/app-container: + =app-container/…»,
#     затем «re-resolved after repair: plan is clean now» и мердж

# 2) запись легла в файл категории, раскладка не переписана:
test -d /etc/portage/package.accept_keywords            # каталог цел
grep -n aimerge /etc/portage/package.accept_keywords/app-container  # строка с маркером
ls -la /etc/portage/package.accept_keywords             # прочие файлы категорий целы

# 3) отмена по аудит-маркеру видит строку внутри каталога (пустой файл остаётся):
sudo python3 -c "
from aimerge import config_edit
print(config_edit.remove_by_run('<run-id>'))            # […/package.accept_keywords/app-container]
print(config_edit.remove_by_run('<run-id>'))            # [] — идемпотентно
"

# 4) недостижимая цель — отказ с путём и причиной, не traceback:
sudo mkdir -p /etc/portage/package.mask/app-misc        # «файл категории» — каталог
sudo aimerge app-misc/<masked-pkg>                    # выбрать правку вида mask
#   → «package-edit refused: cannot write /etc/portage/package.mask/app-misc: …»,
#     меню показывается заново (q — выход без изменений системы),
#     никакого IsADirectoryError в выводе
sudo rmdir /etc/portage/package.mask/app-misc
```

## Правка лицензий идёт в package.license (fix-license-channel-filename, выполняет пользователь)

Раньше вид `accept_license` писал в `package.accept_license` — файл, который
portage не читает: запись выглядела починкой, мердж не менялся.

```bash
# 0) нечитаемого файла быть не должно (и до, и после):
test ! -e /etc/portage/package.accept_license && echo ok

# 1) хост с файловой раскладкой: прогон с находкой unaccepted license
sudo aimerge <категория>/<пакет>     # пакет с непринимаемой лицензией
#   → consent-пункт правки лицензий называет package.license
#   → в stderr «aimerge: editing /etc/portage/package.license: + …»
#   → после выбора: строка с аудит-маркером в package.license, перезапущенный
#     emerge не сообщает о непринимаемой лицензии

# 2) файл создан/дописан, лишнего нет:
grep -n aimerge /etc/portage/package.license
test ! -e /etc/portage/package.accept_license && echo ok
ls -la /etc/portage | grep -c '^d.*package\.'   # раскладка не переписана

# 3) каталожная раскладка (если /etc/portage/package.license — каталог):
test -d /etc/portage/package.license && \
  grep -n aimerge /etc/portage/package.license/<category>

# 4) отмена по аудит-маркеру чистит только строку прогона:
sudo python3 -c "
from aimerge import config_edit
print(config_edit.remove_by_run('<run-id>'))   # […/package.license]
print(config_edit.remove_by_run('<run-id>'))   # [] — идемпотентно
"

## Подсветка блоков решений и типов находок (highlight-decisions-and-findings, выполняет пользователь)

Нужен настоящий терминал (TTY) и возможность повторить команду в pipe.

```bash
# 1) consent-меню в цветном терминале (деградированный план, любой masked-пакет):
sudo aimerge -av =app-container/edk2-bin
#   → перед списком: пустая строка и баннер «── decisions ──…» (жёлтый жирный),
#     после блока — пустая строка;
#   → строки вариантов «[1] …» жёлтые, цифра «[1]» — зелёная; pros/cons/risks
#     тоже жёлтые; «[c]»/«[q]» без зелёного (общее тело блока).

# 2) вопрос агента (живой endpoint, интерактивный прогон с дефицитом фактов):
sudo aimerge -uDN @world
#   → строка вопроса сохраняет question-цвет из llm_colors; опции — жёлтый
#     блок с зелёными цифрами «1.»; кастомный llm_colors (в т.ч. content=off)
#     цвета блока не меняет.

# 3) advisory-отчёт триажа деградированного плана (rc 0, что-то не смержится):
sudo aimerge -uDN @world -av
#   → TTY: теги [severity]/[dep-conflict]/[conflict]/[empty-update] красные,
#     [masked]/[world-file]/[dep-required]/[config-updating] жёлтые,
#     [important]/[warning] циановые; окрашен только тег, остальная строка без кода;
#   → kind-токены строк «llm findings» дайджеста — та же шкала.

# 4) plain-режимы: тот же текст без escape-кодов, разделимость видна:
sudo aimerge -uDN @world -av >run.log 2>&1; grep -c $'\x1b' run.log   # → 0
NO_COLOR=1 sudo aimerge -av =app-container/edk2-bin                    # в TTY без кодов
#   → в файле видны «── decisions», пустые строки-разделители и теги [{kind}]

## Очередь со статус-флагами (fix-queued-plan-parsing, выполнено агентом 2026-11-27)

Стенд: очередь `-auDN @world` из двух обновлений, оба `[ebuild     U ~]`
(dev-libs/jemalloc-5.4.0-r2, app-misc/yazi-26.9.1). Прогонялось от исходников репо
(`sudo env PYTHONPATH=$PWD/src python3 -m aimerge.cli ...`).

```bash
# 1) digest считает обновления с флагами статуса (было: пустая очередь):
sudo aimerge -p -auDN @world
#   → проверено: «tier 5: 2 pkg(s) — dev-libs/jemalloc-5.4.0-r2, app-misc/yazi-26.9.1»

# 2) consent-меню описывает реальную очередь merge:
sudo aimerge -auDN --ask @world        # в TTY; q — выход без изменений
#   → проверено: «[2] merge the queue as shown (2 package(s), tiers 5;
#     5 finding(s) stay unresolved)» (до фикса: «0 package(s), tiers unknown»);
#     не-TTY stdin — штатный legacy «Proceed?» без диалога, EOF → «interrupted;
#     nothing changed», rc 0, ни снапшота, ни merge не создано

## Советник в consent-диалоге (consent-question-channel, выполнено агентом 2026-11-27)

Стенд: деградированный `-auDN @world` (конфликт sys-firmware/edk2-bin с пином qemu),
эндпоинт strata/qwen3.8-flash. Прогон в TTY (`script`) от исходников репо; свободный
текст вводится в ответ consent-меню.

```bash
sudo aimerge -auDN --ask @world      # в TTY; далее — вопрос свободным текстом
#   → проверено, раунд 1 («для чего нужен edk2-bin и что сделать, чтобы он обновился?»):
#     канал прочитал plan-артефакт, world, elog (tool: read_file_window/grep_log),
#     сделал pretend-гипотезу (tool: pretend_emerge), на исчерпании раундов
#     инструментов получил заключительный ответ без инструментов (finish=stop) —
#     содержательный ответ по-русски (зачем пакет, почему 202608_p1 не появляется,
#     что делать), затем перерисованное меню, ни одно действие не исполнено;
#     до фикса тот же вопрос ронял запуск (AttributeError на Response)
#   → проверено, раунд 2 («какой пункт меню ты советоваешь исходя из прошлого ответа?»):
#     запрос ушёл с историей (23 сообщения, включая прошлый tool-обмен и ответ),
#     ответ сослался на прошлый раунд («deselect не выбирайте»); q → «operator
#     aborted; nothing changed», rc 0 (--ask), ни снапшота, ни merge не создано

## Deselect по дословной строке world (fix-deselect-world-atom, выполняет пользователь)

Живой хост. В `/var/lib/portage/world` есть `sys-firmware/edk2-bin` (установлен
202408_p1, кандидат обновления 202608_p1) и слотовые записи `sys-devel/gcc:14`/`:15`.
Проверка меняет мир — делать после копии world.

```bash
cp -a /var/lib/portage/world /var/lib/portage/world.bak.$$
sudo aimerge -auDN @world          # в TTY; находка конфликта sys-firmware/edk2-bin
#   → пункт меню deselect формулируется без версии кандидата: «remove
#     sys-firmware/edk2-bin from the world set (emerge --deselect
#     sys-firmware/edk2-bin)» — атом = дословная строка world, не CPV находки;
#   → выбрать пункт: команда снимает ровно одну строку world (прочитать файл:
#     запись ушла, соседние слоты/пакеты не задеты);
#   → повторить deselect уже снятой записи (или слота, которого нет в world): emerge
#     печатает «No matching atoms found in "world"» и выходит с кодом 0 — aimerge
#     помечает это «no effect», печатает точную ручную команду, НЕ засчитывает
#     починку в repairs и НЕ предлагает вариант вновь (меню пересобирается без него);
#   → до фикса слот-атом = CPV находки (sys-firmware/edk2-bin-202608_p1) и emerge
#     обрывался: «!!! 'sys-firmware/edk2-bin-202608_p1' is not a valid package atom».
cp -a /var/lib/portage/world.bak.$$ /var/lib/portage/world   # вернуть мир
```

## Имена risk-tiers в выводе и во вводе (name-risk-tiers)

Живой хост, только чтение (прогон `-p` и consent-диалог с отказом; мутаций нет).
Экза из рабочего дерева: `/home/sheridan/development/emerge-ai/.venv/bin/aimerge`
(установленный `/usr/bin/aimerge` — сборка до изменения, там ещё номера).

```bash
# 1. дайджест плана и doctor: уровни названы именами, номеров нет
sudo AIMERGE_CONFIG=/tmp/no-llm.json /…/.venv/bin/aimerge -p @system
#   aimerge plan digest:
#     boot: 44 pkg(s) — sys-devel/gnuconfig-20260517, sys-apps/baselayout-2.18-r1, …
#     shell: 5 pkg(s) — app-shells/bash-5.3_p20-r1, sys-apps/coreutils-9.12, …
#     network: 1 pkg(s) — sys-apps/iproute2-7.2.0
#   aimerge doctor: 50 package(s) at boot, shell, network in queue (total estimate ~36min 58s):
#     boot: sys-apps/baselayout-2.18-r1 — critical subsystem, changes can make the host unbootable
#   grep -c 'tier [0-9]|tier<=|tiers [[' по всему выводу → 0

# 2. consent-диалог: оператор называет уровень словом (нужен TTY)
printf 'оставь только сетевой уровень\nq\n' | sudo script -qec "/…/.venv/bin/aimerge -a app-editors/vim" /dev/null
#   [1] merge the queue as shown (5 package(s), levels rest; 2 finding(s) stay unresolved)
#   ответ модели: «…очередь относится к rest, поэтому фильтр «только сетевой уровень»
#     дал бы пустой набор: отбрасывать нечего…» — имя из реплики понято, встречи
#     «уточните номер» нет; затем «q» → «operator aborted; nothing changed»
```

## Отказ автономности на смешанной очереди (fail-closed-autonomy-levels)

Живой хост. Прогон без мутаций: матрица отказывает до merge, точка восстановления
создаётся и тут же удаляется. Экза из рабочего дерева
(`/home/sheridan/development/emerge-ai/.venv/bin/aimerge`), потому что
`/usr/bin/aimerge` — сборка до изменения.

```bash
# смешанная очередь: baselayout = boot, vim = rest (уровни взяты из кэша тиров)
sudo -E /…/.venv/bin/aimerge --noninteractive app-editors/vim sys-apps/baselayout
echo $?   # 7
```

Ожидаемое (проверено 2026-11-29, run 8842795cf259):

```
aimerge: running: emerge app-editors/vim sys-apps/baselayout --pretend
  boot: 1 pkg(s) — sys-apps/baselayout-2.18-r1
  rest: 5 pkg(s) — dev-util/xxd-2025.08.24-r1, … app-editors/vim-9.2.1275, …
aimerge: running: btrfs subvolume snapshot -r / /.snapshots/aimerge/8842795cf259
aimerge: packages at protected levels are queued: sys-apps/baselayout-2.18-r1 (boot)
aimerge: autonomy gate: merge blocked — --noninteractive: refusing auto-merge at
  levels boot, rest; run interactively or pass
  --i-understand-what-i-am-doing-and-take-full-responsibility-for-consequences
aimerge: running: btrfs subvolume delete /.snapshots/aimerge/8842795cf259
```

Что смотреть:

- `grep -n 'aimerge: running:'` — ровно один `emerge` и тот с `--pretend`: до мутаций
  дело не дошло (до изменения эта же очередь получала AUTO и мёржила baselayout);
- в обосновании отказа названы оба уровня и нет номеров (`grep -c 'tier [0-9]|tiers [[0-9]'`
  по выводу → 0);
- снэпшот удалён: `btrfs subvolume list /.snapshots | grep aimerge` — пусто.

Половину AUTO (`rest`-очередь проходит) живьём не проверять: это настоящий merge.
Она закрыта юнит-проверками `test_mutation_gate_rest_tier_audits_and_allows` и
`test_autonomy_needs_every_level_to_be_rest`.

## Проверка `tier-classification-evidence` (доказательства, ключ кэша, смета)

Хост: read-only прогон `-p` (мутаций нет), конфиг с живым эндпоинтом. Экза —
`.venv/bin/aimerge` (установленный `/usr/bin/aimerge` — сборка до изменения).
Перед прогоном кэш сохранён: `sudo cp -a /var/lib/aimerge/tiers.json
/root/tiers.json.v1.20261130.bak`.

```bash
# смета и прогресс на полном плане
sudo AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p @world \
  > /tmp/out.txt 2> /tmp/err.txt
# ключ кэша: флаг вне набора пакета / флаг внутри набора / откат
sudo USE="-kde"  AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p app-editors/vim 2>&1 | grep -c tiering
sudo USE="-gpm"  AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p app-editors/vim 2>&1 | grep -c tiering
sudo             AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p app-editors/vim 2>&1 | grep -c tiering
```

Проверено 2026-11-30:

```
aimerge: plan has 686 package(s), 673 without a cached risk tier (~56min 5s of model
  calls at ~5s each, ~2s of host evidence already collected)
aimerge: tiering 1/673 sys-devel/gnuconfig-20260517
aimerge: tiering 36/673 x11-libs/xtrans-1.6.0
```

- смета напечатана **до** первого `sending request to LLM` (строки 28–30 `/tmp/err.txt`);
- `grep -c '^aimerge: ' /tmp/out.txt` → 0 при 691 строке `ebuild`: stdout — только
  вывод emerge, смета и прогресс в stderr;
- `grep -n 'aimerge: running:'` → ровно один `emerge -p @world`: мутаций не было;
- сборка снимки на 686 пакетах — ~2 с (строка сметы), что и было обещано в design;
- прогон остановлен на 36-м пакете (полный цикл — тот самый час с лишним, ради
  которого затеян `tier-classification-throughput`); запись кэша при этом атомарна,
  файл остался читаемым.

Кэш после (`/var/lib/aimerge/tiers.json`):

| было | стало |
|---|---|
| схема v1, 151 запись, 20 575 байт | `version: 2`, 41 запись + `prior` 151, 462 147 байт |

Ни одна прежняя запись не потеряна: 151 ушла в `prior` и в новом запросе всплывает
как `previously classified as: 5 (rest) — re-evaluate on the evidence above`
(проверено на `app-alternatives/ninja` эхом запроса). Запись схемы v2 на
`app-editors/vim`: `flags_key` — 31 подписанный флаг (`+lua`, `-selinux`,
`+python_single_target_python3_13`), `use_state` — 470 флагов (весь эффективный
`USE`, а не только ключ), `deps_summary` с пересечениями (`in_system:
virtual/editor, virtual/pager`), `answer` — сырой JSON модели.

Ключ кэша, три прогона подряд по `grep -c tiering`:

| правка | строк прогресса | смысл |
|---|---|---|
| `USE=-kde` (флага нет в IUSE vim) | 0 | попадание: флаг вне набора пакета ключ не меняет |
| `USE=-gpm` (флаг есть в IUSE vim) | 1 | промах по `app-editors/vim`, остальное из кэша |
| без правки (откат) | 0 | прежняя раскладка снова попадает, обе записи живут |

Стоимость вызова после изменения (36 запросов того же прогона, по парам
`tiering … → LLM answered in Ns`): медиана 5.9 с, среднее 11.5 с, максимум 56.5 с.
`CLASSIFY_SECONDS_PER_CALL` поднят до измеренного среднего (11.5), иначе смета
обещала бы ~56 минут там, где цикл идёт вдвое дольше: тот же план теперь читается
`~2h 9min of model calls at ~12s each`. Размер записи ~11 КБ — это
вход и в открытый вопрос design про кап/сжатие `use_state` (673 записи ≈ 7 МБ).

## Замеры перед `tier-classification-throughput` (задачи 1.1–1.3)

Хост: read-only (`-p`), живой эндпоинт из `/etc/portage/aimerge.json`. Замеры делали
одноразовые скрипты (не входят в репозиторий) — ниже способ, повторить можно по
описанию:

- **1.1** — 36 запросов классификации из прогона `@world`, разбор пар
  `tiering … → LLM answered in Ns` из stderr; сборка снимка — замер
  `PortageContext.reverse_deps_index()` и чтения `CONTENTS` на 674 пакетах плана;
- **1.2** — по плану `@world`: для каждого `cat/pkg` число установленных обратных
  зависимостей, членство в `@system`/`@world` и список файлов из `CONTENTS`; правило
  «лист вне `@system`» и то же плюс проверка служебных путей; проверка ложных
  срабатываний по всем известным уровням (42 записи кэша v2 + 18 подсказок);
- **1.3** — обращения к модели из конфигурации: 4 коротких запроса последовательно и в
  2 потока, 4 одновременных запроса с настоящим промптом, один запрос-батч по восьми
  пакетам, уровень которых уже известен из кэша (сравнение уровней).

Замерено 2026-11-30:

| что | результат |
|---|---|
| один запрос классификации (с доказательствами) | медиана 5.9 с, среднее 11.5 с, максимум 56.5 с (36 запросов) |
| сбор снимка на 674 пакета | 0.53 с индекс `vdb` + 0.41 с `CONTENTS` = 1.4 мс/пакет |
| 4 запроса последовательно / в 2 потока | wall 7.3 с / 7.6 с (медиана запроса 1.8 с → 3.8 с) |
| 4 одновременных тяжёлых запроса | wall 240 с, один запрос по таймауту |
| батч из 8 реальных пакетов | 172.3 с = 21.5 с/пакет; 2 расхождения уровня: `virtual/os-headers` 1 → 5, `media-fonts/font-util` 4 → 5 |
| правило «лист вне `@system`» | 306/674 (45 %), 3 ложных: `sys-boot/grub` (1), `ipw2100/ipw2200-firmware` (3) |
| + проверка служебных следов в `CONTENTS` | 269/674 (40 %), 0 ложных на 19 известных уровнях |
| `@world` как признак строгости | непригоден: 649 пакетов из 686 в world-плане состоят в `@world` |

Выводы (детали — `design.md` этого change'а): параллельность на одном эндпоинте не
ускоряет, батч медленнее одиночных запросов и размягчает уровень, поэтому экономия
ищётся в отказе от обращений (прослойка по содержимому файлов) и в потолке числа
вызовов; параллельность остаётся настройкой с дефолтом 1.

## Потолок разбора, объявленные уровни и прослойка (tier-classification-throughput)

Хост: живой эндпоинт из `/etc/portage/aimerge.json`; экза — `.venv/bin/aimerge`
(установленный `/usr/bin/aimerge` — сборка до изменения). Прогоны read-only (`-p`) и
безвопросный `-uDN @world` до отказа гейта; мутаций не было. Кэш до начала сохранён:
`sudo cp -a /var/lib/aimerge/tiers.json /root/tiers.json.pre-throughput.bak`
(42 записи). Потолок для прогонов задан отдельным конфигом, чтобы не платить за
полный план: `/root/aimerge-ceiling.json` — копия боевого с
`tier_max_calls: 3`, `tier_max_seconds: 0`.

```bash
sudo env AIMERGE_CONFIG=/root/aimerge-ceiling.json .venv/bin/aimerge -p @world \
  > /tmp/w1-o 2> /tmp/w1-e
```

Проверено 2026-11-30 (`-p @world`, `tier_max_calls=3`, rc 0):

```
aimerge: plan has 686 package(s), 453 without a cached risk tier (~1h 26min 50s of model
  calls at ~12s each, ~3s of host evidence already collected)
aimerge: closed before the model: 13 hint, 35 cache, 185 heuristic
aimerge: the loop stops at 3 call(s) of model work; 450 package(s) sit past it, and what
  is past it stays conservative unless the operator says otherwise
aimerge: tiering 1/453 x11-libs/xtrans-1.6.0 … tiering 3/453 x11-themes/hicolor-icon-theme-0.17
aimerge: classification budget reached — 236 of 686 package(s) have a level, in 55s
aimerge:   so far: boot 7, shell 5, network 3, display 4, rest 217
aimerge:   450 package(s) still have no level; continuing costs up to 3 more call(s)
aimerge:   stopping now leaves them at the conservative level (fail-closed)
```

- смета печатает и то, что закрыто без модели, и то, что останется за потолком;
  предварительный итог напечатан, вопроса нет (`grep -c 'continue classifying'` → 0) —
  `-p` вопроса не задаёт;
- `grep -c '^aimerge: ' /tmp/w1-o` → 0 при 712 строках `ebuild`: stdout — только вывод
  emerge, смета/прогресс/итог в stderr;
- `run.classification` прогона — `{"max_calls": 3, "max_seconds": 0, "concurrency": 1,
  "model_calls": 3, "sources": {"cache": 35, "hint": 13, "llm": 3, "fallback": 450,
  "heuristic": 185}}`, в дайджесте — `levels by source: fallback 450, heuristic 185,
  cache 35, hint 13, llm 3`;
- в кэш записано ровно то, что было получено: 42 → 230 записей, из них 185 новых
  `source: heuristic` и 3 `source: llm`; 450 `fallback`-пакетов в кэше не появились;
- само тирование стоило 55 с из 1658 с план-фазы. Остальное — сводка плана (185 с,
  промпт со всеми 686 пакетами) и семь обращений агента к деградированному плану
  (344 с). Классификатор перестал быть узким местом плана.

### Прослойка на живом плане: 185 пакетов и одна ложная

`source = heuristic` в кэше — 185 пакетов (27 % плана; остальные кандидаты уже были
закрыты подсказкой или кэшем). Выборка имён — штатные `rest`: `sys-process/htop`,
`sys-fs/ncdu`, темы курсоров, плагины openrgb, `net-analyzer/mtr`.

Ложное ослабление нашлось одно, и его не было в выборке задач 1.1–1.3 (там проверялись
19 известных уровней): `x11-misc/lightdm-gtk-greeter` — лист вне `@system`, единственный
конфиг `/etc/lightdm/lightdm-gtk-greeter.conf`, а уровень его — `display`, потому что
через него происходит графический вход. Следы входа (`/etc/lightdm/`, `xsessions`,
`wayland-sessions`, `xgreeters`) добавлены к служебным следам правила, 185 записей
`source: heuristic` из кэша вычищены: правило выводит их заново, модель для этого не
зовётся. Открытый хвост — версия правила в самой записи кэша (`tasks.md` этого change'а).

### Безвопросный прогон за потолком остаётся fail-closed (задача 6.3)

`-uDN @world` — это 148 пакетов (обновления мира), `-p @world` без `-uDN` — 686 (весь
набор): прогоны 6.2 и 6.3 поэтому разной величины.

```bash
sudo env AIMERGE_CONFIG=/root/aimerge-ceiling.json \
  .venv/bin/aimerge --noninteractive -uDN @world
```

Проверено 2026-11-30: rc 7, wall 418 с.

```
aimerge: closed before the model: 2 hint, 1 cache, 2 heuristic
aimerge: the loop stops at 3 call(s) of model work; 140 package(s) sit past it, and what
  is past it stays conservative unless the operator says otherwise
aimerge: classification budget reached — 8 of 148 package(s) have a level, in 50s
aimerge:   140 package(s) still have no level; continuing costs up to 3 more call(s)
aimerge:   stopping now leaves them at the conservative level (fail-closed)
aimerge: autonomy gate: merge blocked — --noninteractive: refusing auto-merge at levels
  boot, rest; run interactively or pass --i-understand-what-i-am-doing-and-take-…
```

- вопросов нет, предварительный итог напечатан; дайджест мутационного прогона уходит в
  stderr и содержит `levels by source: fallback 140, llm 3, heuristic 2, hint 2, cache 1`;
- `running:` в логе один — `emerge -uDN @world --pretend`; точка восстановления создана
  и тотчас удалена (`btrfs subvolume snapshot -r` → `subvolume delete`), мутаций нет;
- в журнале гейта — `decision: denied`, `tiers: [1, 5]`, `tier_names: ["boot", "rest"]`.

### Вопрос на границе разбора (задача 6.4)

Терминал под `script` (иначе интерактив не определяется), ответы подаются заранее; на
consent-диалоге — EOF, поэтому прогон ничего не меняет.

```bash
printf 'да\nдовольно\n' | script -qec "sudo env LC_ALL=C.UTF-8 \
  AIMERGE_CONFIG=/root/aimerge-ceiling.json .venv/bin/aimerge -uDN @world" /tmp/live64a.log
printf 'остальное rest\n' | script -qec "… тот же прогон …" /tmp/live64b.log
```

Проверено 2026-11-30:

- **A («да», затем «довольно»)** — первый итог `11 of 148 package(s) have a level, in
  54s`, вопрос `продолжать разбор? [y] продолжить · [N] довольно · или назовите
  уровень, например "остальное rest" или "sys-apps/portage boot": `; после «да» — ещё три
  обращения и второй итог `14 of 148 … in 1min 59s` с тем же вопросом; «довольно»
  остановило цикл, остаток получил conservative уровень;
- **B («остальное rest»)** — `levels by source: operator 131, cache 12, llm 3, hint 2`:
  остаток разбора закрыт уровнем оператора, новых обращений к модели не было;
- вместе с уровнем напечатано закрепление: `to keep it, declare it in
  /etc/portage/aimerge/tiers/rest/: "gui-apps/wl-clipboard-2.3.0" (+130 more) — one
  package per line; aimerge never writes there`;
- consent-диалог задан отдельно и уже после ответа на вопрос разбора — `merge the queue
  as shown (148 package(s), levels boot, display, rest; 7 finding(s) stay unresolved)`;
  на EOF — `interrupted; nothing changed`, код 130, `running:` в логе один (только
  план-фаза), точка восстановления не создана;
- в кэше нет ни одной записи `operator`, `fallback` или `declared` — только `llm`,
  `heuristic` и записи, появившиеся до появления поля `source`; `/etc/portage/aimerge`
  не создан и не изменён (был пуст — стал пуст).

### Объявленные уровни и правило без модели (задача 2.7)

Объявления — в `AIMERGE_TIERS_DIR=/tmp/aimerge-tiers` (боевой `/etc/portage/aimerge`
не создаётся), конфиг с `"endpoint": null` — так модель не может ответить вовсе, и
уровень двигают только объявление, подсказка, кэш и правило.

```bash
printf 'app-text/tree\n' | sudo tee /tmp/aimerge-tiers/network/manual
printf 'x11-base/xorg-server\n' | sudo tee /tmp/aimerge-tiers/display/manual
printf 'gui-wm/hyprland\n' | sudo tee /tmp/aimerge-tiers/rest/manual
sudo env AIMERGE_TIERS_DIR=/tmp/aimerge-tiers AIMERGE_CONFIG=/root/aimerge-noendpoint.json \
  .venv/bin/aimerge -p @world
```

Проверено 2026-11-30 (rc 0, wall 678 с — почти всё на резолв):

```
aimerge plan digest:
  levels by source: fallback 445, heuristic 183, cache 43, hint 12, declared 3
  445 pkg(s) were not researched and sit at the conservative level
```

| пакет | было | стало |
|---|---|---|
| `app-text/tree-2.2.1` | запись кэша `tier 5` (rest) | `tier 3` со способом `declared` |
| `x11-base/xorg-server-21.1.26` | разбирался бы правилом/моделью | `tier 4` со способом `declared` |
| `gui-wm/hyprland-0.57.2` | `fallback` (`boot`) | `tier 5` со способом `declared` |

- `grep -c 'sending request'` → 0, сметы и строк прогресса нет: без модели обещать
  модель нечего (спека progress-logging: «Модель недоступна — смета не врёт»);
- предупреждений о объявлениях нет, пустая строка в файле объявления — тоже не ошибка;
- запись `app-text/tree` в кэше осталась прежней (`tier 5`, помечена как запись до
  появления `source`) — объявление её не перезаписало; в кэше вообще нет записей
  `declared` и `operator`. Строгий случай «ключ кэша совпал и проиграл объявлению»
  покрыт тестом `test_a_declaration_beats_a_measured_cache_record_and_leaves_it`;
- кэш вырос с 59 до 242 записей: 183 из них — `heuristic`, выведенные правилом заново
  (проверка 2.7 и нашла дефект: ветка «нет клиента» стояла перед правилом, и хост без
  эндпоинта терял 183 пакета, которые правило умеет закрывать само; исправлено, тест
  `test_the_rule_answers_on_a_host_without_a_model`).

Вторая половина проверки — объявление поверх **совпавшей** записи кэша и снятие
объявления. Два пакета с готовыми записями (`app-arch/7zip` — `rest`, `app-arch/zstd` —
`boot`), конфиг без endpoint, три прогона подряд (`-p` на два атома, обращений к модели
везде 0):

```bash
printf 'app-arch/7zip\n' | sudo tee /tmp/aimerge-tiers/network/manual
printf 'app-arch/zstd\n' | sudo tee /tmp/aimerge-tiers/display/manual
```

| прогон | `app-arch/7zip-26.06` | `app-arch/zstd-1.6.0` |
|---|---|---|
| без объявления | `tier 5`, `source: cache` | `tier 1`, `source: cache` |
| объявлены `network` / `display` | `tier 3`, `source: declared` | `tier 4`, `source: declared` |
| строки убраны | `tier 5`, `source: cache` | `tier 1`, `source: cache` |

Ключ кэша при этом совпадал (одна и та же машина, те же флаги), то есть объявление
выиграло именно у прочитанной записи; контрольная сумма `/var/lib/aimerge/tiers.json`
до первого прогона и после третьего — `d43528218c899dabedac7589fde39bdb`, обе записи в
нём остались с прежними уровнями и `source: llm`.

### Потолок по времени в безвопросном прогоне (побочный замер)

`-p -uDN app-arch/7zip app-arch/zstd` боевым конфигом (дефолты `tier_max_calls: 90`,
`tier_max_seconds: 600`) развернулся в 50 пакетов, 41 без записи кэша. Разбор шёл 399 с,
35 пакетов закрыты моделью, и оставшиеся 6 получили консервативный уровень — сработала
граница **времени**, а не числа вызовов:

```
aimerge: plan has 50 package(s), 41 without a cached risk tier (~7min 52s of model
  calls at ~12s each, ~0s of host evidence already collected)
aimerge: closed before the model: 1 declared, 8 cache
```

Вопроса не было: прогон без терминала, и это то поведение, которое требует спека —
за границей в неинтерактиве пакет молча получает `fallback` и в кэш не пишется.

## Агрегат ответов классификации (tier-answer-aggregate)

Хост: живой эндпоинт из `/etc/portage/aimerge.json`, экза — `.venv/bin/aimerge`. Все
прогоны read-only или прерваны на consent-вопросе (EOF = «ничего не исполнять»);
мутаций не было — в логах только `emerge … --pretend`. Кэш к началу: 283 записи.

```bash
sudo env LC_ALL=C.UTF-8 AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p app-editors/vim
sudo env LC_ALL=C.UTF-8 AIMERGE_CONFIG=/etc/portage/aimerge.json .venv/bin/aimerge -p @system
# вопрос советчику согласия: первым — ответ на вопрос потолка, иначе реплика уходит туда
printf 'довольно\nкакие пакеты очереди относятся к boot и почему? чего в этом списке не хватает?\n' \
  | sudo script -qec "env LC_ALL=C.UTF-8 AIMERGE_CONFIG=/etc/portage/aimerge.json \
      .venv/bin/aimerge -a @system" /tmp/live-agg-sys2.log
```

### Файл, ссылка в дайджесте, форма строк (задача 4.2)

`-p app-editors/vim` (rc 0, план из 5 пакетов) и `-p @system` (rc 0, 50 пакетов):

```
aimerge plan digest:
  levels by source: llm 20, fallback 18, cache 6, hint 6
  level justifications: /var/lib/aimerge/runs/4e25e80a0906/tier-answers.json
  18 pkg(s) were not researched and sit at the conservative level
```

`tier-answers.json` в каталоге прогона — 24 957 байта, 50 строк, отсортирован от
`boot` к `rest`; `source` разложен как `llm 20, fallback 18, cache 6, hint 6`, из них
`deterministic: true` у 24 (прослойка, подсказка, conservative). Кэш-попадания несут
происхождение: `source: cache` + `obtained: llm` + разобранный `answer`, то есть
пакет, о котором в этом прогоне модель молчала, приходит со своим обоснованием.

### Усечение на живом документе (задача 4.2)

Бюджет общего контекста — `consent.TIER_ANSWER_BUDGET` (8 КБ). Тот же документ @system
в общий контекст входит так:

```
блок 7 713 байта из 26 222 · truncated: true · dropped: 34 · сохранено 16 строк
уровни сохранённых строк: boot, shell            # rest вырезан целиком
… "dropped": 34}
[capped; полный текст: /var/lib/aimerge/runs/0605c898d0fa/tier-answers.json]
```

Строгий конец (`boot`, `shell`) остался, отсечены целые пакеты со стороны `rest`, путь
к полному файлу назван. Срез для разбора сбоя (`strict_slice`) на том же документе —
13 строк и 1 501 байт, `rest` в него не входит.

### Советчик согласия отвечает по агрегату (задача 4.2)

`-a app-editors/vim`, вопрос «почему у app-editors/vim такой уровень и чем он
обоснован?» — ответ взят из строк документа, способ назван прямо (EOF после реплики,
`aimerge: interrupted; nothing changed`, обращения к модели — 1):

```
app-editors/vim-9.2.1275 — уровень rest (остальное).
Как получен: ответ модели (llm), взят из кэша (source: cache, evidence: collected);
это НЕ детерминированный вывод — deterministic: false.
Доказательства: dependents 2 (virtual/editor, virtual/pager), dependencies 24,
enabled_flags 14, in_system_set: false …
```

`-a @system`, вопрос «какие пакеты очереди относятся к boot и почему? чего в этом
списке не хватает?» — советчик перечислил все 11 `boot`-пакетов с указанием способа на
каждый, включая различение детерминированного и модельного (`app-alternatives/awk —
НЕ вывод модели: fallback, консервативный уровень по умолчанию`), и сам назвал путь к
полному документу; каталог прогона входит в read-only джейл, поэтому он дочитал файл
инструментами (`read_file_window`, `grep_log`) вместо того, чтобы гадать про усечение.

Побочное, но полезное наблюдение: свободная реплика в интерактиве сначала уходит
**вопросу потолка** — в первом прогоне `@system` текст «какие пакеты … boot» был принят
как указание уровня, и 12 пакетов получили `source: operator` с обоснованием
`named by the operator in this run, not researched` и `deterministic: true` (в кэш ни
одна такая строка не легла). Чтобы реплика дошла до советчика согласия, на вопрос
потолка надо ответить отдельно («довольно»).

### Изоляция при `-v` и чтение прогонов без файла (задачи 3.1–3.3, 4.3)

Пара прогонов `-p app-editors/vim` на отдельных кэшах (`AIMERGE_TIERS_CACHE=/tmp/…`),
с `-v` и без:

```
grep -c '\[reasoning\]' stderr(-v) → 11        grep -c '\[reasoning\]' stderr(без -v) → 0
наборы (cpv, tier, source) в обоих агрегатах совпадают
ни одного куска рассуждений («We need answer JSON only. Need classify …») ни в одном агрегате
"Classify package:" — нет ни в одном агрегате
```

Тексты `reason` между прогонами различаются — это разные ответы модели, а не следствие
`-v`; байт-в-байт равенство агрегата при фиктивном ответе закреплено тестом
`test_verbose_dump_is_noisy_and_the_document_is_identical`.

Деградация: `-p app-editors/vim` с конфигом без эндпоинта (`{"language": "ru"}`) — rc 0,
прогон `7d4d5285fed6`, `tier_answers: null`, файла в каталоге прогона нет, и в дайджесте
плана строки `level justifications` нет. У готового прогона файл был временно переименован —
`state.load_run` читается (`tier_answers` указывает в никуда), пост-запусковый дайджест
печатается и называет путь, кода возврата не меняет: ссылка, а не содержимое.
