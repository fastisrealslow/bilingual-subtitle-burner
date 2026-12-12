from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import title_rewrite as T

SOURCE='有些就是老药新用，啊，本来是比较治疗肝病的，又发现它有治疗别的病，它也是有效的，嗯，而且效果非常好。'

def test_claim_cannot_be_moved_back_to_old_indication():
    assert T.research_scope_error('林园：治肝病效果极好','老药有了新用途',SOURCE)
    assert T.research_scope_error('林园：有些老药有了新用途','老药新用不用研发',SOURCE)
    assert T.research_scope_error('林园：有些老药也能有新用途','老药有了新用途',SOURCE)
    assert not T.research_scope_error('林园：治肝病效果极好','药物原用途','原来治疗肝病效果极好。')


def test_indication_example_cannot_become_universal_effectiveness():
    assert T.research_scope_error('林园：老药新用，效果非常好且过程简单','老药新用效果非常好',SOURCE)
    assert T.research_scope_error('林园：有些老药有新用途','老药有新用途',SOURCE)
    assert not T.research_scope_error('林园：有些老药在使用中发现新用途','有些老药有新用途',SOURCE)


def test_extracted_quote_must_name_its_object_on_each_surface():
    incomplete='又发现它有治疗别的病'
    assert T.unresolved_subject_error('林园：'+incomplete,'有些老药有新用途')
    assert T.unresolved_subject_error('林园：有些老药有新用途',incomplete)
    assert not T.unresolved_subject_error('林园：研究一家企业才发现它有竞争力','有些就是老药新用')
