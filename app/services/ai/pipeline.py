"""Настоящая обработка записи.

1. Расшифровка (статус `transcribing`): запись режется на куски, каждый кусок расшифровывается
   с разметкой спикеров. Спикеры внутри куска помечены номерами 0, 1, 2…, но между кусками
   номера не связаны: «спикер 0» во втором куске может быть другим человеком.
2. Разделение по голосам (`diarizing`): языковая модель читает весь разговор и сводит метки
   кусков в настоящих участников, а если в разговоре звучат имена («Олег, сможешь…») — подписывает их.
3. Итоги (`summarizing`): вторым запросом модель пишет резюме, решения и задачи с ответственными и сроками.
"""

import json
import logging
import tempfile
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.models import MeetingStatus
from app.services.ai.audio import split_audio
from app.services.ai.openrouter import OpenRouterClient
from app.services.ai.types import (
    AiError,
    ProcessingResult,
    ResultSegment,
    ResultSpeaker,
    ResultTask,
)

log = logging.getLogger(__name__)

Progress = Callable[[MeetingStatus, float], None]

# Соседние реплики одного спикера склеиваем, если пауза меньше этого и текст не слишком длинный.
MERGE_GAP_MS = 1_500
MERGE_MAX_CHARS = 600


def run_pipeline(
    audio_path: Path,
    meeting_date: date,
    settings: Settings,
    client: OpenRouterClient,
    progress: Progress,
) -> ProcessingResult:
    with tempfile.TemporaryDirectory(prefix="protokol-") as tmp:
        raw = transcribe_chunks(audio_path, Path(tmp), settings, client, progress)
    if not raw:
        raise AiError("В записи не найдено речи")

    progress(MeetingStatus.DIARIZING, 0.0)
    speakers, segments = unify_speakers(raw, settings, client)
    progress(MeetingStatus.DIARIZING, 1.0)

    progress(MeetingStatus.SUMMARIZING, 0.0)
    overview, decisions, tasks = summarize(speakers, segments, meeting_date, settings, client)
    progress(MeetingStatus.SUMMARIZING, 1.0)
    return ProcessingResult(speakers, segments, overview, decisions, tasks)


# ---------------------------------------------------------------- 1. расшифровка


class RawSegment:
    """Реплика до сведения спикеров: `label` вида `"<кусок>:<спикер>"`."""

    __slots__ = ("label", "start_ms", "end_ms", "text")

    def __init__(self, label: str, start_ms: int, end_ms: int, text: str):
        self.label, self.start_ms, self.end_ms, self.text = label, start_ms, end_ms, text


def transcribe_chunks(
    audio_path: Path, workdir: Path, settings: Settings, client: OpenRouterClient, progress: Progress
) -> list[RawSegment]:
    progress(MeetingStatus.TRANSCRIBING, 0.0)
    chunks = split_audio(audio_path, workdir, settings.ai_chunk_sec)
    extra = json.loads(settings.openrouter_stt_extra) if settings.openrouter_stt_extra else None
    result: list[RawSegment] = []
    for i, chunk in enumerate(chunks):
        response = client.transcribe(
            chunk.path, model=settings.openrouter_stt_model, language=settings.ai_language, extra=extra
        )
        result += segments_from_response(response, chunk_index=i, offset_sec=chunk.offset_sec)
        progress(MeetingStatus.TRANSCRIBING, (i + 1) / len(chunks))
    return result


def segments_from_response(
    response: dict[str, Any], *, chunk_index: int, offset_sec: float
) -> list[RawSegment]:
    """Достаёт реплики из ответа `verbose_json`. Спикер берётся из сегмента, а если его там нет — из слов."""
    words = response.get("words") or []
    out: list[RawSegment] = []
    for seg in response.get("segments") or []:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start, end = float(seg.get("start") or 0), float(seg.get("end") or 0)
        speaker = seg.get("speaker")
        if speaker is None:
            speaker = _majority_speaker(words, start, end)
        out.append(
            RawSegment(
                label=f"{chunk_index}:{speaker if speaker is not None else 0}",
                start_ms=int((offset_sec + start) * 1000),
                end_ms=int((offset_sec + max(end, start)) * 1000),
                text=text,
            )
        )
    if not out and str(response.get("text") or "").strip():
        # Модель вернула только сплошной текст — одна реплика на весь кусок.
        duration = float(response.get("duration") or 0)
        out.append(
            RawSegment(
                label=f"{chunk_index}:0",
                start_ms=int(offset_sec * 1000),
                end_ms=int((offset_sec + duration) * 1000),
                text=str(response["text"]).strip(),
            )
        )
    return out


def _majority_speaker(words: list[dict[str, Any]], start: float, end: float) -> Any:
    counts: dict[Any, int] = {}
    for w in words:
        sp = w.get("speaker")
        if sp is not None and start - 0.05 <= float(w.get("start") or 0) <= end + 0.05:
            counts[sp] = counts.get(sp, 0) + 1
    return max(counts, key=counts.get) if counts else None


# ---------------------------------------------------------------- 2. спикеры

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
    labels = _ordered_unique(s.label for s in raw)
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
    order = _ordered_unique(label_to_group[s.label] for s in raw)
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


# ---------------------------------------------------------------- 3. итоги

SUMMARY_SYSTEM = """Ты составляешь протокол рабочей встречи по расшифровке на русском языке.
Ответь только JSON-объектом такого вида:
{"overview": "резюме встречи в 2–4 предложениях",
 "decisions": ["принятое решение", "..."],
 "tasks": [{"title": "что сделать, начиная с глагола",
            "assignee": "имя ответственного или null",
            "due_date": "YYYY-MM-DD или null"}]}
Правила:
- Пиши только то, что действительно прозвучало. Ничего не придумывай.
- Решение — то, о чём договорились. Задача — конкретное поручение кому-то.
- Ответственный — имя участника, как оно указано в расшифровке, иначе null.
- Сроки вида «до пятницы», «завтра», «через неделю» переводи в дату, считая от даты встречи. Нет срока — null.
- Если решений или задач нет, верни пустые списки."""


def summarize(
    speakers: list[ResultSpeaker],
    segments: list[ResultSegment],
    meeting_date: date,
    settings: Settings,
    client: OpenRouterClient,
) -> tuple[str, list[str], list[ResultTask]]:
    names = {s.id: s.name for s in speakers}
    transcript = "\n".join(f"{names[s.speaker_id]}: {s.text}" for s in segments)
    answer = client.chat_json(
        model=settings.openrouter_llm_model,
        system=SUMMARY_SYSTEM,
        user=(
            f"Дата встречи: {meeting_date.isoformat()} ({_weekday_ru(meeting_date)}).\n\n"
            f"Расшифровка:\n{transcript}"
        ),
    )
    overview = str(answer.get("overview") or "").strip()
    if not overview:
        raise AiError("Нейросеть не составила итоги")
    decisions = [str(d).strip() for d in (answer.get("decisions") or []) if str(d).strip()]
    tasks = []
    for t in answer.get("tasks") or []:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").strip()[:500]
        if not title:
            continue
        assignee = t.get("assignee")
        assignee = str(assignee).strip()[:100] if isinstance(assignee, str) and assignee.strip() else None
        tasks.append(
            ResultTask(title=title, assignee=assignee, due_date=_parse_due(t.get("due_date"), meeting_date))
        )
    return overview, decisions, tasks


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


# ---------------------------------------------------------------- вспомогательное


def _transcript_with_labels(raw: list[RawSegment]) -> str:
    return "\n".join(f"[{s.label}] {s.text}" for s in sorted(raw, key=lambda s: s.start_ms))


def _ordered_unique(items) -> list:  # noqa: ANN001
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


_WEEKDAYS = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")


def _weekday_ru(d: date) -> str:
    return _WEEKDAYS[d.weekday()]
