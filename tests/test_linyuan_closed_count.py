from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import produce_cn as p


def test_sentence_final_exclusive_count():
    entries=[dict(start_sec=0,end_sec=5.0,zh='也就全球就这一个。')]
    layout=dict(line_capacity=18,subtitle_font_px=42)
    groups=p.source_caption_groups(entries,layout)
    assert groups==['也就全球就这一个']
    assert p.apply_semantic_groups(entries,groups,18)[0]['zh']==groups[0]
    with pytest.raises(ValueError):
        p.apply_semantic_groups(entries,['也就全球就这','一个'],18)


@pytest.mark.parametrize('text',['也就全球就这一个','还有一个。','就这一个，','就这一个公司。','他们说这个。'])
def test_classifier_or_missing_stop_still_fails(text):
    e=[dict(start_sec=0,end_sec=5.0,zh=text)]
    assert not p.closed_count(e,'就这一个')
    with pytest.raises(ValueError):
        p.apply_semantic_groups(e,['就这一个','公司'] if '公司' in text else [text],18)
