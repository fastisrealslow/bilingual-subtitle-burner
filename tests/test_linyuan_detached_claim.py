from title_rewrite import detached_claim_error, relation_error


def test_titles_keep_negation_with_its_object():
    s='中国大概占四分之一的人口，可能，嗯不对的。未来的需求在扩大的，这个是不会错的。'
    assert relation_error('林园：不对的，市场未来需求在扩大','未来需求',s)
    assert not detached_claim_error('林园：市场未来需求在扩大','未来需求',s)
    assert not detached_claim_error('这个估值是不对的，怎么算？','估值',s)


def test_exclusivity_must_not_ignore_following_counterexample():
    s='烟酒还是能够唯一能够给人带来快乐的东西，食品，糖分也能给人带来快乐，是吧？'
    assert detached_claim_error('林园：烟酒唯一能带人快乐','白酒',s,[s])
    assert detached_claim_error('林园：龙头占比小','唯一机会','唯一机会',['龙头占比小'])
    assert not detached_claim_error('林园：龙头占比小','白酒',s,[s])
    assert not detached_claim_error('唯一的产品','产品','唯一的产品',['唯一的产品'])
    assert not detached_claim_error('白酒不是唯一能带来快乐的东西','白酒',s,[s])


def test_no_unquoted_english_adjectives():
    assert detached_claim_error('林园：别的都 risky','分红','别的都是有风险的')
    assert not detached_claim_error('林园：分红','ROIC','公司回报')
    assert not detached_claim_error('林园：比较 risky','分红','这个比较 risky')
