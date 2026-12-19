"""Преобразование разных форматов распознавания в реплики с общими таймкодами."""

from dataclasses import dataclass
from typing import Any


@dataclass(slots=True, eq=False)
class RawSegment:
    """Метка участника уникальна только внутри одного фрагмента записи."""

    label: str
    start_ms: int
    end_ms: int
    text: str


def segments_from_response(
    response: dict[str, Any], *, chunk_index: int, offset_sec: float
) -> list[RawSegment]:
    """Достаёт реплики из ответа `verbose_json`.

    Модели отдают спикеров по-разному: одни — у сегментов, другие (например ElevenLabs) — только у слов,
    а сегмент у них один на весь кусок. Поэтому, если у слов есть спикеры, реплики собираются из слов
    по сменам голоса; иначе берутся сегменты как есть.
    """
    words = [w for w in (response.get("words") or []) if w.get("type") in (None, "word") and w.get("word")]
    if any(w.get("speaker") is not None for w in words):
        return _segments_from_words(words, chunk_index, offset_sec)

    out: list[RawSegment] = []
    for seg in response.get("segments") or []:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start, end = float(seg.get("start") or 0), float(seg.get("end") or 0)
        speaker = seg.get("speaker")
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


# Реплика из слов обрывается на смене голоса, на паузе дольше этой
# и на конце предложения, если реплика уже длинная.
WORD_PAUSE_SEC = 1.5
WORD_SOFT_LIMIT = 40


def _segments_from_words(
    words: list[dict[str, Any]], chunk_index: int, offset_sec: float
) -> list[RawSegment]:
    out: list[RawSegment] = []
    cur: list[dict[str, Any]] = []
    cur_speaker: Any = None

    def flush() -> None:
        if not cur:
            return
        text = " ".join(str(w["word"]).strip() for w in cur).strip()
        if text:
            out.append(
                RawSegment(
                    label=f"{chunk_index}:{cur_speaker if cur_speaker is not None else 0}",
                    start_ms=int((offset_sec + float(cur[0].get("start") or 0)) * 1000),
                    end_ms=int((offset_sec + float(cur[-1].get("end") or cur[-1].get("start") or 0)) * 1000),
                    text=text,
                )
            )
        cur.clear()

    for w in words:
        speaker = w.get("speaker", cur_speaker)
        if cur:
            pause = float(w.get("start") or 0) - float(cur[-1].get("end") or 0)
            sentence_end = str(cur[-1]["word"]).rstrip().endswith((".", "!", "?", "…"))
            if (
                speaker != cur_speaker
                or pause > WORD_PAUSE_SEC
                or (sentence_end and len(cur) >= WORD_SOFT_LIMIT)
            ):
                flush()
        cur_speaker = speaker
        cur.append(w)
    flush()
    return out
