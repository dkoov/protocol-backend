"""Настоящая обработка записи.

1. Расшифровка (статус `transcribing`): запись режется на куски, каждый кусок расшифровывается
   с разметкой спикеров. Спикеры внутри куска помечены номерами 0, 1, 2…, но между кусками
   номера не связаны: «спикер 0» во втором куске может быть другим человеком.
2. Разделение по голосам (`diarizing`): языковая модель читает весь разговор и сводит метки
   кусков в настоящих участников, а если в разговоре звучат имена («Олег, сможешь…») — подписывает их.
3. Итоги (`summarizing`): вторым запросом модель пишет резюме, решения, подробный протокол по темам
   и задачи с ответственными и сроками.

Документы встречи (регламенты, договоры, ТЗ) помогают на двух шагах: названия и имена из них
подсказываются модели расшифровки, а сам текст получает модель итогов — чтобы ссылаться на пункты.
"""

import json
import logging
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.models import MeetingStatus
from app.services.ai.audio import split_audio
from app.services.ai.openrouter import OpenRouterClient
from app.services.ai.transcript_parser import RawSegment, segments_from_response
from app.services.ai.types import (
    AiError,
    Document,
    ProcessingResult,
    Progress,
    ResultSegment,
    ResultSpeaker,
    ResultTask,
    ResultTopic,
    Summary,
)
from app.services.documents import documents_for_prompt, key_terms

log = logging.getLogger(__name__)

# Соседние реплики одного спикера склеиваем, если пауза меньше этого и текст не слишком длинный.
MERGE_GAP_MS = 1_500
MERGE_MAX_CHARS = 600


def run_pipeline(
    audio_path: Path,
    meeting_date: date,
    documents: list[Document],
    settings: Settings,
    client: OpenRouterClient,
    progress: Progress,
    language: str | None = None,
) -> ProcessingResult:
    """`language` — код языка записи («ru», «en»); пустая строка — модель определит сама."""
    lang = settings.ai_language if language is None else (language or None)
    with tempfile.TemporaryDirectory(prefix="protokol-") as tmp:
        terms = key_terms([text for _, text in documents]) if documents else []
        raw = transcribe_chunks(audio_path, Path(tmp), settings, client, progress, terms, lang)
    if not raw:
        raise AiError("В записи не найдено речи")

    progress(MeetingStatus.DIARIZING, 0.0)
    speakers, segments = unify_speakers(raw, settings, client)
    progress(MeetingStatus.DIARIZING, 1.0)

    progress(MeetingStatus.SUMMARIZING, 0.0)
    summary = summarize(speakers, segments, meeting_date, documents, settings, client)
    progress(MeetingStatus.SUMMARIZING, 1.0)
    return ProcessingResult(speakers, segments, summary)


def transcribe_chunks(
    audio_path: Path,
    workdir: Path,
    settings: Settings,
    client: OpenRouterClient,
    progress: Progress,
    keyterms: list[str] | None = None,
    language: str | None = None,
) -> list[RawSegment]:
    progress(MeetingStatus.TRANSCRIBING, 0.0)
    chunks = split_audio(audio_path, workdir, settings.ai_chunk_sec)
    extra = json.loads(settings.openrouter_stt_extra) if settings.openrouter_stt_extra else None
    terms = keyterms or None
    result: list[RawSegment] = []
    for i, chunk in enumerate(chunks):
        try:
            response = client.transcribe(
                chunk.path,
                model=settings.openrouter_stt_model,
                language=language,
                extra=extra,
                keyterms=terms,
            )
        except AiError as e:
            if not terms or e.status_code != 400:
                raise
            # Не все модели принимают подсказки — повторяем без них и больше не передаём.
            log.warning("модель расшифровки не приняла keyterms, продолжаем без них")
            terms = None
            response = client.transcribe(
                chunk.path, model=settings.openrouter_stt_model, language=language, extra=extra
            )
        result += segments_from_response(response, chunk_index=i, offset_sec=chunk.offset_sec)
        progress(MeetingStatus.TRANSCRIBING, (i + 1) / len(chunks))
    return result


UNIFY_SYSTEM = """Ты помогаешь разобрать расшифровку рабочей встречи на русском языке.
Запись разрезана на куски, в каждом куске говорящие помечены метками вида "кусок:номер", например "0:1".
Метки разных кусков могут относиться к одному и тому же человеку.
Задача: определить, сколько на самом деле участников, и какие метки принадлежат каждому.
Если по разговору понятно имя участника (к нему обращаются по имени или он представляется), укажи имя.
Если имени нет — name = null. Не выдумывай имена.
Ответь только JSON-объектом:
{"speakers": [{"labels": ["0:0", "1:1"], "name": "Олег"}, {"labels": ["0:1"], "name": null}]}
Каждая метка из расшифровки должна встретиться ровно один раз."""


def unify_speakers(
    raw: list[RawSegment], settings: Settings, client: OpenRouterClient
) -> tuple[list[ResultSpeaker], list[ResultSegment]]:
    labels = list(dict.fromkeys(s.label for s in raw))
    groups: list[tuple[list[str], str | None]]
    single_chunk = len({lbl.split(":")[0] for lbl in labels}) == 1
    try:
        answer = client.chat_json(
            model=settings.openrouter_llm_model,
            system=UNIFY_SYSTEM,
            user=_transcript_with_labels(raw),
        )
        groups = _validate_groups(answer, labels)
    except AiError:
        if not single_chunk:
            log.warning("сведение спикеров не удалось, оставляем метки кусков как есть")
        groups = [([lbl], None) for lbl in labels]

    # Нумеруем участников по первому появлению в разговоре.
    label_to_group = {lbl: gi for gi, (lbls, _) in enumerate(groups) for lbl in lbls}
    order = list(dict.fromkeys(label_to_group[s.label] for s in raw))
    group_to_id = {gi: f"spk_{n}" for n, gi in enumerate(order)}
    speakers = [
        ResultSpeaker(id=group_to_id[gi], name=(groups[gi][1] or f"Спикер {n + 1}"))
        for n, gi in enumerate(order)
    ]
    segments = [
        ResultSegment(group_to_id[label_to_group[s.label]], s.start_ms, s.end_ms, s.text)
        for s in sorted(raw, key=lambda s: s.start_ms)
    ]
    return speakers, merge_adjacent(segments)


def _validate_groups(answer: dict[str, Any], labels: list[str]) -> list[tuple[list[str], str | None]]:
    groups: list[tuple[list[str], str | None]] = []
    seen: set[str] = set()
    for item in answer.get("speakers") or []:
        lbls = [str(x) for x in (item.get("labels") or []) if str(x) in labels and str(x) not in seen]
        if not lbls:
            continue
        seen.update(lbls)
        name = item.get("name")
        name = str(name).strip()[:100] if isinstance(name, str) and name.strip() else None
        groups.append((lbls, name))
    # Метки, про которые модель забыла, становятся отдельными участниками.
    groups += [([lbl], None) for lbl in labels if lbl not in seen]
    if not groups:
        raise AiError("пустой ответ о спикерах")
    return groups


def merge_adjacent(segments: list[ResultSegment]) -> list[ResultSegment]:
    merged: list[ResultSegment] = []
    for seg in segments:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and prev.speaker_id == seg.speaker_id
            and seg.start_ms - prev.end_ms <= MERGE_GAP_MS
            and len(prev.text) + len(seg.text) <= MERGE_MAX_CHARS
        ):
            merged[-1] = ResultSegment(
                prev.speaker_id, prev.start_ms, max(prev.end_ms, seg.end_ms), f"{prev.text} {seg.text}"
            )
        else:
            merged.append(seg)
    return merged


SUMMARY_SYSTEM = """Ты составляешь протокол рабочей встречи по расшифровке на русском языке.
Ответь только JSON-объектом такого вида:
{"overview": "краткое резюме встречи в 2–4 предложениях",
 "topics": [{"title": "тема", "summary": "что обсудили и к чему пришли, 2–5 предложений"}],
 "decisions": ["принятое решение", "..."],
 "tasks": [{"title": "что сделать, начиная с глагола",
            "assignee": "имя ответственного или null",
            "due_date": "YYYY-MM-DD или null"}]}
Правила:
- Пиши только то, что действительно прозвучало. Ничего не придумывай.
- topics — подробный протокол: темы в том порядке, в каком их обсуждали.
- Решение — то, о чём договорились. Задача — конкретное поручение кому-то.
- Ответственный — имя участника, как оно указано в расшифровке, иначе null.
- Сроки вида «до пятницы», «завтра», «через неделю» переводи в дату, считая от даты встречи. Нет срока — null.
- Если к встрече приложены документы и в разговоре на них ссылаются, укажи документ и пункт
  в теме, решении или задаче, например «по п. 4.2 Регламента закупок». Документы — справка:
  не переноси из них то, что на встрече не обсуждали.
- Если решений или задач нет, верни пустые списки."""


def summarize(
    speakers: list[ResultSpeaker],
    segments: list[ResultSegment],
    meeting_date: date,
    documents: list[Document],
    settings: Settings,
    client: OpenRouterClient,
) -> Summary:
    names = {s.id: s.name for s in speakers}
    transcript = "\n".join(f"{names.get(s.speaker_id, s.speaker_id)}: {s.text}" for s in segments)
    docs = documents_for_prompt(documents)
    user = f"Дата встречи: {meeting_date.isoformat()} ({_weekday_ru(meeting_date)}).\n\n"
    if docs:
        user += f"Документы к встрече:\n{docs}\n\n"
    user += f"Расшифровка:\n{transcript}"
    answer = client.chat_json(model=settings.openrouter_llm_model, system=SUMMARY_SYSTEM, user=user)

    overview = str(answer.get("overview") or "").strip()
    if not overview:
        raise AiError("Нейросеть не составила итоги")
    decisions = [str(d).strip() for d in (answer.get("decisions") or []) if str(d).strip()]
    topics = []
    for t in answer.get("topics") or []:
        if isinstance(t, dict) and str(t.get("title") or "").strip() and str(t.get("summary") or "").strip():
            topics.append(ResultTopic(str(t["title"]).strip()[:200], str(t["summary"]).strip()))
    tasks = []
    for t in answer.get("tasks") or []:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").strip()[:500]
        if not title:
            continue
        assignee = t.get("assignee")
        assignee = str(assignee).strip()[:100] if isinstance(assignee, str) and assignee.strip() else None
        due = _parse_due(t.get("due_date"), meeting_date)
        tasks.append(ResultTask(title=title, assignee=assignee, due_date=due))
    return Summary(overview=overview, decisions=decisions, topics=topics, tasks=tasks)


def _parse_due(value: Any, meeting_date: date) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        due = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    # Защита от галлюцинаций: срок в прошлом или дальше чем через год — скорее ошибка модели.
    if due < meeting_date or due > meeting_date + timedelta(days=366):
        return None
    return due


def _transcript_with_labels(raw: list[RawSegment]) -> str:
    return "\n".join(f"[{s.label}] {s.text}" for s in sorted(raw, key=lambda s: s.start_ms))


_WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _weekday_ru(d: date) -> str:
    return _WEEKDAYS[d.weekday()]
