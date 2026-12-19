from app.services.ai.transcript_parser import segments_from_response


def test_plain_text_uses_chunk_offset_and_duration():
    response = {"text": "  Доброе утро  ", "duration": 3.5}
    (line,) = segments_from_response(response, chunk_index=2, offset_sec=60)
    assert (line.label, line.text) == ("2:0", "Доброе утро")
    assert (line.start_ms, line.end_ms) == (60000, 63500)


def test_empty_phrases_are_skipped_and_negative_duration_is_clamped():
    response = {"segments": [{"text": " "}, {"speaker": 4, "text": "Да", "start": 2, "end": 1}]}
    (line,) = segments_from_response(response, chunk_index=1, offset_sec=10)
    assert line.label == "1:4"
    assert line.start_ms == line.end_ms == 12000
