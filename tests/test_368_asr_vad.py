"""Diarization intervals preserve the upstream VAD packing contract."""

import ast
import inspect

from dpe.asr import whisperx_adapter
from dpe.asr.whisperx_adapter import diarization_intervals


def reference_packing(segments, chunk_size=30):
    """Expected upstream behavior, packing intervals by the window's extent."""
    chunks = []
    for segment in segments:
        if chunks and segment.end - chunks[-1][0] <= chunk_size:
            chunks[-1] = (chunks[-1][0], segment.end)
        else:
            chunks.append((segment.start, segment.end))
    return chunks


def test_368_diarization_vad_packs_and_covers():
    islands = [(0, 2), (2.5, 5), (6, 9)]
    prepared = diarization_intervals(islands)
    assert [(r.start, r.end) for r in prepared] == islands
    assert reference_packing(prepared) == [(0, 9)]
    long = diarization_intervals([(0, 70)])
    assert reference_packing(long) == [(0, 30), (30, 60), (60, 70)]
    assert all(row.end - row.start <= 30 for row in long)
    assert sum(row.end - row.start for row in long) == 70
    turns = [(0, 25), (20, 45), (40, 70)]
    prepared = diarization_intervals(turns)
    assert [(r.start, r.end) for r in prepared] == [(0, 25), (25, 45), (45, 70)]
    for start, end in turns:
        assert sum(max(0, min(row.end, end) - max(row.start, start)) for row in prepared) == end - start
    tree = ast.parse(inspect.getsource(whisperx_adapter))
    local_vad = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == "LocalVad")
    assert "merge_chunks" not in {node.name for node in local_vad.body if isinstance(node, ast.FunctionDef)}
