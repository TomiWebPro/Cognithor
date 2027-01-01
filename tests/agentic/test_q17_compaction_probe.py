"""Q17 compaction probe: head-preview attribution and allowed model rung."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from q17_compaction_probe import MODEL_REF, head_preview_facts  # noqa: E402


def test_default_model_is_allowed_rung():
    assert MODEL_REF in ("opencode-go::hy4-flash", "opencode-go::beam-contributor")


def test_head_preview_facts_distinguishes_compacted_head_from_other_sections():
    # FACT-1 sits inside the <=200-char head after [compacted:; FACT-2 only
    # appears later in the same tab body (or in another tab), so it must not
    # be attributed to the head preview.
    ctx = ("[tab 1] [read_from_file]\n[compacted: 1200 chars hidden] "
           "file 1 of the archive\nFACT-1: zephyr\n" + "x" * 400 +
           "\nFACT-2: quartz\n[tab 2] [Past Actions]\nFACT-3: ember\n")
    assert head_preview_facts(ctx, 3) == [1]


def test_note_shape_head_preview_counts_as_fact():
    ctx = ("[tab 8] [Note: q17 facts]\n  [compacted: 329 chars hidden] "
           "ID: l230p41h 1: zephyr ⏳ 995 interactions left\n")
    assert head_preview_facts(ctx, 3) == [1]


def test_no_compacted_marker_gives_no_head_preview():
    ctx = "[tab 2] [Past Actions]\nread_from_file -> FACT-1: zephyr\n"
    assert head_preview_facts(ctx, 3) == []
