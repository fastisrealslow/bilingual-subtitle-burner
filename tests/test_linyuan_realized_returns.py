from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'linyuan'))
import title_quantity_context as q
import title_rewrite as writer


def test_recalled_gain_must_not_become_target():
    source='我就去买了那些美国的金融股，都是便宜的。你回头一看，都是最少十倍，给你挣了。'
    assert writer.population_scope_error('金融危机时投美国银行，因便宜预期十倍','当时便宜',source)
    assert q.error('金融危机时买金融股','预计能赚10倍',source)
    assert not q.error('回头一看赚了十倍','当时便宜',source)
    assert not q.error('预计能赚十倍','最初的目标','那时预计能赚十倍。'+source)
    assert not q.error('预计能赚十倍','最初的目标','回头一看，已经赚了两倍。')


def test_uncertain_fraction():
    source='中国可是占全球大概四分之一的人口，可能嗯不对的。未来需求会扩大。'
    assert q.error('全球四分之一人口带来需求','看医药',source)
    assert q.error('看医药','约四分之一人口',source)
    assert not q.error('看医药','未来需求在扩大',source)
    assert not q.error('约四分之一人口','看医药','占全球大概四分之一的人口。')
    assert not q.error('四分之一人口','看医药','占全球四分之一的人口。')
