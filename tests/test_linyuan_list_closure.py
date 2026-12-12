from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as p


def test_intact_final_list_only():
    e=[dict(zh='白酒、咖啡这些。',start_sec=0,end_sec=2)]
    assert p.unfinished_caption_tail('这些')
    assert p.final_caption_enumeration(e)=='白酒咖啡这些'
    groups=p.source_caption_groups(e,dict(line_capacity=12,subtitle_font_px=44))
    assert groups==['白酒咖啡这些']
    assert len(p.apply_semantic_groups(e,groups,12,44))==1
    # Existing boundary repair merges a split list. No fragment may survive.
    assert [r['zh'] for r in p.apply_semantic_groups(e,['白酒','咖啡这些'],12,44)]==groups


@pytest.mark.parametrize('raw',['白酒咖啡这些。','白酒、咖啡这些','白酒、咖啡这些企业。','白酒、咖啡这些。后来又说。','我看好这些。','如果、因为这些。','比如说白酒、咖啡这些。','白酒、咖啡这些？','白酒、咖啡这些，'])
def test_no_relaxation_for_open_clauses(raw):
    assert not p.final_caption_enumeration([dict(zh=raw)])
