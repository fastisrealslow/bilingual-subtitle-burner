"""Recheck a market investment misclassified as a company named '领域'."""
import re


def market_event(cues,pick):
    import publishing_experiment as story
    claim=pick['story_selection']
    if (claim['kind']!='company_case' or set(claim)!={'version','kind','subject_quote',
            'event_quote','detail_quote','transcript_sha256'}):
        return pick
    subjects=story.title_focus(claim)['subjects']
    audience_question=(subjects==['投资者'] and re.search('投资者.{0,8}问',claim['subject_quote'])
                       and re.search('行业|板块|偏股|偏债|资产配置',claim['subject_quote'])
                       and re.search('买了.{0,5}债|买入.{0,5}债券|买了.{0,5}股票',claim['event_quote']))
    if not audience_question and (not subjects or set(subjects)-{'领域','方面','方向','板块','行业','类别'}):
        return pick
    event=claim['event_quote']
    if (not re.search('我(?:们)?',event) or (not audience_question and not re.search('港股|美股|A股',event))
            or not re.search('买入|卖出|持有|建仓|增持|买了|卖了',event)
            or not re.search('当时|以前|去年|前年|以来|过去|曾经|已经|开始|[零一二三四五六七八九〇0-9]{4}年',event)
            or re.search(r'您|你|他们|如果|没有|不会|计划|打算|明年|将来|准备|可能|建议|[？?]',event)
            or story.future_holding_subject(claim['subject_quote'])):
        return pick
    text=''.join(c['text'] for c in cues[pick['start']:pick['end']+1])
    if claim['version']!=story.VERSION or story.digest(text)!=claim['transcript_sha256']:
        return pick
    # Rebind all three unchanged quotes under the normal personal-event rules.
    # No title, fact review, publication profile or receipt is supplied here.
    row={k:claim[k] for k in ('subject_quote','event_quote','detail_quote')}
    try:
        result=story.validate_choices(cues,[pick],dict(choices=[dict(
            index=0,kind='personal_story',**row)]))
    except ValueError:
        return pick
    return result[0] if len(result)==1 else pick
