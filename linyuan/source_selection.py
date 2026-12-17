"""Select complete, continuous source Q&A blocks without a text-model verdict.

This extracts actual questions and their following answers. It does not invent
semantic approval; all existing media, attribution and subtitle gates still run.
"""
import re
import editorial_policy as editorial
from headline_policy import quote_candidates, score, complete

VERSION = 52

STOP = re.compile(r'[。！？!?][”’」』\"]?\s*$')
QUESTION = re.compile(
    r'请问|想问|请教|您[^。]*[？?]|您.{0,100}(?:怎么|如何|能否|能不能|有没有|什么|哪些|怎样|多少|吗|呢|是否|建议|期待|分享|聊聊)'
    r'|你(?:们)?(?:是|当时|现在|未来|到底|最看好|对|认为|觉得|能|会|怎|如|在|的)[^。]{0,100}(?:怎么|如何|能不能|有没有|什么|哪些|怎样|多少|谁|吗|呢|是否|建议|期待|分享|聊聊)[^。！？?]*[？?]'
    # A literal interviewer continuation may omit 您/你 while naming the
    # held asset: “那这未来会继续看好茅台？” Keep the following actual
    # holding answer separate from the preceding incident question. Require
    # the continuation, future marker, continued investment action and object;
    # a guest's bare 为什么/是吧 is still not a new host turn.
    r'|^(?:那|那么)[，,\s]*(?:这)?(?:未来|以后|今后)(?:还)?会继续'
    r'(?:看好|持有|投资)[^。！？?，,]{2,16}(?:吗|呢)?[？?]$'
    r'|(?:怎么|如何|能不能).{0,40}您'
    # #942 starts with “免税行业的机会，你怎么看？”: do not consume 怎
    # and then require a second 怎么 as the longer 你... pattern does.
    r'|你(?:们)?(?:怎么看|怎么想|如何看待|有什么看法)[^。！？?]*[？?]'
    r'|(?:有|有的)投资者问|(?:主持人|网友|观众).{0,6}(?:提问|问到|想问)'
    r'|你还认为[^。]{0,100}[？?]'
    r'|(?:继续|再).{0,8}(?:给我们|给大家).{0,6}(?:讲讲|说说)'
    # Broadcast interviewers often omit 您/你. Require a host/topic prompt
    # as well as an interrogative; a guest's 是吧/为什么 stays in the answer.
    r'|(?:好[，,]|好的|另外|我们(?:最近讨论|就放眼|在操作中)|如果真的要投资)'
    r'.{0,220}(?:是不是|会不会|哪些|什么方法|怎么样|哪一条|哪一句|能否)[^。！？?]*[？?]'
    r'|(?:那么就目前来看|当前配置|如果用一句话来指导投资者|哪一句话来体现)'
    r'[^。！？?]{0,100}[？?]'
    # Interviewers sometimes omit 您/你 and ask directly which factors to
    # watch when selecting a stock/company in an industry. Require both the
    # investment object and the concrete “关注哪/什么” request so a guest's
    # rhetorical question is not promoted into a host turn.
    r'|(?:股票|公司|行业)[^。！？?]{0,120}关注(?:哪|什么)[^。！？?]{0,30}[？?]'
    # Source100 #6 uses short topic cards without 您/你. Missing these
    # questions falsely joined seven unrelated answers into a 195s clip.
    r'|^(?:对[^。！？?]{1,30}(?:有什么|有何)(?:投资)?(?:建议|看法|期待)'
    r'|有哪些[^。！？?]{1,30}值得推荐'
    r'|(?:年轻|普通|新入市的)(?:股民|投资者)[^。！？?]{0,12}该怎么[^。！？?]{1,25}'
    r'|想成为[^。！？?]{1,20}需要做到[^。！？?]{1,20}'
    r'|未来(?:中国|我国)?(?:股市|资本市场)[^。！？?]{0,30}吗'
    r'|(?:个股涨跌|股市大势)[^。！？?]{1,40}有没有[^。！？?]{1,20}'
    r'|最近[^。！？?]{0,12}有什么[^。！？?]{0,12}新的(?:认识|看法)吗)[？?]$')
TOPIC_CHANGE = re.compile(
    r'(?:我们|咱们).{0,8}(?:下面|下一个|另外一个|换个).{0,5}话题|(?:我们|咱们).{0,5}(?:来聊聊|再来谈)'
    # An interviewer can announce the next topic in a statement before the
    # next question. Keep its lead-in out of the previous answer, regardless
    # of the subject matter or source. Explicit same-topic continuation stays.
    r'|^(?:好(?:的)?|那(?:么)?|其实|[啊呃嗯，,\s])*(?:我们|咱们)'
    r'(?:还|是|也|想|要|先|再|[啊呃嗯，,\s]){0,16}'
    r'(?:接下来|下面|接着)(?:来|[啊呃嗯，,\s]){0,4}(?:聊|谈|讨论)'
    r'(?!(?:一?下)?[，,\s]*(?:同一|这个|这一|刚才的))(?:一?下)?')
FOLLOWUP = re.compile(r'(?:我|我们).{0,12}(?:有所担心|想追问|想进一步问|顺带.{0,3}问)|(?:这个|这一).{0,20}(?:我|我们).{0,5}(?:完全认同|完全同意)')
TRANSITION = re.compile(TOPIC_CHANGE.pattern+'|'+FOLLOWUP.pattern)
# A final bare modal question has no object or predicate (e.g. “它有没有。”).
# It is an ASR/truncated-source tail, not a complete ending. Remove only that
# trailing sentence; never shorten an interior sentence or a complete phrase
# such as “有没有价值”。
INCOMPLETE_TAIL = re.compile(r'(?:有没有|能不能|会不会|是不是|要不要|可不可以)[。！!]*\s*$')
SPEECH_CHANGE = re.compile(
    r'(?:我|我们)(?:接下来|下面|现在).{0,12}(?:谈谈|讲讲|说说|介绍一下)'
    r'|(?:我|我们).{0,4}对(?:今天|当前|现在)的?[^。！？]{0,15}(?:市场|经济)'
    r'.{0,15}(?:判断|看法|分析)'
    # Reviewed source100 #79 is a continuous keynote, not an interview. These
    # are its literal speaker-announced boundaries: first from market timing to
    # what to invest in, then from the industry case to medical-domain support.
    # They prevent arbitrary fixed-length slicing while exposing two complete
    # 120-330s source spans to every unchanged media/editorial gate.
    r'|我再讲一下[^。！？]{0,24}接下来我们应该投什么'
    r'|我指的是药物[，,]一定是药物'
    # #79 changes both subject and camera after completing the domestic-crisis
    # examples. End that complete statement before the source switches to a
    # wide stage shot; do not weaken the continuous-face requirement.
    r'|这是境内的[，,]境外的'
    # Reviewed CPU transcripts #7/#68 explicitly announce these chapter
    # changes. Generic rhetorical questions are not chapter boundaries.
    r'|那么我就详细就讲一下'
    r'|那么我们又找到了一个今天投资'
    r'|我再讲一下为什么我说重要'
    r'|那我们怎么想呢[？?]所以未来的投资方向'
    r'|那剩下的就是你[，,]你就炒股')

# A keynote may announce its next subject by asking and answering its own
# explicit topic question. These are complete source sentence/cue boundaries,
# not a licence to split on every rhetorical 为什么/是吧 or on a keyword in an
# example. Real BV1RJ411Q7Ki has these headings, but v41 treated the remaining
# 17 minutes as one oversized interviewer answer and offered no candidates.
SELF_TOPIC_SECTION = re.compile(
    r'^我(?:们)?投资的(?:核心|原则|方法)是什么[？?]$'
    r'|^我(?:们)?(?:是)?(?:怎么|如何)研究(?:医药|中药|企业|公司|行业)的[？?]$'
    r'|^股市是怎么赚钱的[？?](?:就是[^。！？!?]{2,30}[。！!])?$')

# Long keynotes also announce numbered chapters without phrasing them as a
# question.  These are observable source boundaries, not semantic guesses or
# fixed-duration cuts.  Keep the expressions narrow: a casual “first/second”
# inside an example must not split a speech.
KEYNOTE_SECTION = re.compile(
    r'(?:那么)?投资啊[^。！？]{0,24}今天讲第一最重要的'
    r'|那么第二个[，,][^。！？]{0,24}投资要赚大钱'
    r'|(?:好了[，,]?)?接下来(?:就是)?我们要谈成长性'
    r'|(?:好了[，,]?)?接下来我就讲这个投资')
# Source46 ends its answer, then starts a separate recap at an exact cue.
# Treat the explicit new section as a boundary, without guessing its speaker.
# A long, complete recap may still be selected independently below.
SUMMARY_SECTION = re.compile(r'^(?:简单|我(?:们)?(?:再|来)?|那我(?:们)?(?:再|来)?)?'
    r'总结(?:一)?下(?:这)?几个关键词[：:]')
OUTRO = re.compile(
    r'(?:互动答疑|精彩分享).{0,25}(?:感谢|谢谢).{0,18}请(?:您)?入座|'
    r'(?:本期|今天的|这次的|本次)(?:节目|对谈|访谈|对话).{0,12}(?:结束|到这里|告一段落)'
    r'|今天.{0,8}就到这里|由于时间.{0,12}(?:不再|结束)'
    r'|今天交流了非常多.{0,12}收获'
    # Reviewed #686: the host's retrospective begins before the formal goodbye.
    r'|今天的对谈.{0,16}林总其实很克制'
    # #68 ends before the host resumes. Its final 114.72s chapter must not
    # borrow the outro/host narration to reach the unchanged 120s minimum.
    r'|我今天就讲这么多'
    r'|(?:聊|谈|交流|讨论)(?:了)?这么多[^。！？!?]{0,40}(?:网友|观众|大家)[^。！？!?]{0,20}(?:学到|学习|收获)')
PROMOTIONAL_REINTRO = re.compile(r'^大家好[，,]我是.{1,8}[，,].{0,30}(?:股东大会|直播)')
HOST_RECAP = r'(?:^|[。！？!?])(?:[啊嗯呃][。！？!?，,\s]*)?好的[，,\s]*(?:刚才|刚刚|前面)(?:您)?(?:说到|提到|谈到)'
HOST_BRIDGE = re.compile(
    # A host can restate an objection without an ASR question mark.
    r'^(?:嗯[，,]?|啊[，,]?)*(?:那|所以)我(?:就|可以这样)?理解[，,](?:其实[，,]?)?'
    r'在您的(?:投资|判断|决策)(?:过程)?(?:当中|中|里)(?:还是|仍然|依然)有(?:很大|一定|不少)的?不确定性[。！!]$'
    r'|'
    r'^(?:嗯|啊|[，, ])*明白[，, ]+(?:那)?(?:我)?(?:刚刚|刚才)林(?:总|老师)(?:跟|给)我们讲(?:的|得).{0,12}(?:充分|清楚|详细)'
    r'|'

    r'总结来看[^。！？!?]{0,24}(?:两位|几位|各位)(?:两位|几位|的|这个|[，,])*嘉宾'
    r'|'
    r'^(?:啊[，,]?|嗯[，,]?|那|好(?:的|了)?[，,]?)*'
    r'(?:感谢林总|谢谢林总|林总(?:也|是|阐述|提到)|小林总也是|您时刻提醒我们)'
    r'|^我们都知道林总|^(?:我看|看)(?:你|您)之前(?:也有|有|说)'
    r'|^(?:嗯[，,]?|好[，,]?|呃[，,]?|那么)*我们知道(?:现在|呢)'
    r'|(?:好的[，,]?好[，,]?|好[，,]那么)(?:那么)?我们(?:说现在|知道现在)'
    r'|^(?:嗯[，,]?|啊[，,]?)*刚才我们在说'
    r'|'+HOST_RECAP)


# Follow-up turns may clarify the same subject; a new question alone is not
# evidence of a new topic. These anchors are deliberately concrete. Broad
# words such as 投资/市场/公司 must never join unrelated answers.
TOPIC_ANCHORS = (
    ('科技', '人工智能', '机器人', 'AI'),
    ('创新药',), ('医药', '药品'), ('中药', '中成药'),
    ('股息', '分红'), ('关税',), ('核心资产',),
    ('茅台',), ('五粮液',), ('片仔癀',), ('房地产',),
)
NEW_SUBJECT = re.compile(r'除了|另外|最后|再问一个|换.{0,4}话题|来谈谈|来聊聊|但我们今天采访')
SPOKEN_SUBJECT = re.compile(r'医药|中药|消费|股票|股市|牛市|熊市|港股|A股|企业|公司|银行|科技|人工智能|投资|股息|分红|股价|估值|波段|短线')
HOST_PREMISE = re.compile(
    r'^(?:(?:但是|但|那么|那|嗯|呃)[，,、 ]?)*'
    r'(?:林(?:总|老师)[，, ]*您(?:也)?(?:是作为|曾经|之前|刚才|提到)|'
    r'我记得(?:你|您)说过|我们知道(?:你|您)之前|'
    r'(?:在)?我们看到(?:你|您)(?:整个的|的)(?:投资|经历|选择))')
BACKREF_QUESTION = re.compile(r'^(?:这{1,2}|那{1,2})(?:一)?点(?:是)?(?:怎么|如何)[^。！？?]{0,40}[？?]')


RECALL_REQUEST = re.compile(
    r'^(?:那|那么)?林(?:总|老师)[，, ]*(?:您)?(?:能不能|可不可以|能否)(?:帮|给|为)我们回忆')
INDEX_PREMISE = re.compile(
    r'^(?:那)?我们(?:发现|看到)(?:其实)?(?:上证指数|深证成指|沪深三百|沪深300|恒生指数)'
    r'.{0,24}(?:高位|低位|高点|低点)(?:就)?是[0-9一二三四五六七八九十百千万零]+点')


def host_premise_start(units, cues, question, lower=0):
    """Recover an explicit addressed premise, never invent an antecedent.

    Source311 starts a selected question with “但在你那里…是吗” after
    dropping the host's 牛熊 premise. Its next “这一点是怎么做到的” is
    another question only because a direct addressed host premise precedes it.
    Bound the lookup by real sentence ends, time, and intervening questions.
    """
    for i in range(question - 1, max(lower, question - 3) - 1, -1):
        if (cues[units[question]['start']]['start']-cues[units[i]['start']]['start']>30
                or question_unit(units[i]['text'])):
            break
        if (RECALL_REQUEST.search(units[question]['text']) and INDEX_PREMISE.search(units[i]['text'])):
            return i
        if HOST_PREMISE.search(units[i]['text']):
            return i
    return None


def promotional_cta(text):
    # Actual library308 ends with a seller's 小黄车 pitch. Preserve the raw
    # source, but do not make that extra commercial sentence our own outro.
    if re.search(r'比如|举例|有人说|他说|不要|不能|不是',text):
        return False
    return bool(re.fullmatch(
        r'(?:[^。！？!?]{1,18}[，,])?(?:下[面方](?:的)?(?:小黄车|购物车)|(?:小黄车|购物车|商品橱窗))'
        r'.{0,6}(?:有售|购买|下单|拍下)[。！!]*',text))


def contextual_self_answer(units,cues,index):
    """Keep a source's opening question AND answer when its topic follows."""
    text=units[index]['text']
    if not re.fullmatch(r'(?:这个|该)行业[^。！？!?]{0,12}是不是[^。！？!?]{1,12}[？?]是[^。！？!?]{1,12}[。！!]',text):
        return False
    start=cues[units[index]['start']]['start']
    # A sentence beginning at 12s can finish after 20s. Judge topic presence
    # from its original timed cue, not the end of the whole joined sentence.
    opening=''.join(c['text'] for c in cues[units[index]['start']:units[-1]['end']+1]
                    if c['start']-start<=20)
    return bool(re.search(r'AI|人工智能|医药|白酒|半导体|新能源|食品饮料',opening))


def question_unit(text):
    # Quoted examples and a speaker's rhetorical self-questions are not a host
    # turn. Explicit 您/请问 remains a real question even in a long sentence.
    if SELF_TOPIC_SECTION.fullmatch(text):
        return False
    if not re.search(r'您|请问|请教', text) and re.search(
            r'比如|就像|我说[：:]|很多人问我|所以很多人问我|我的意思', text):
        return False
    return bool(QUESTION.search(text) or RECALL_REQUEST.search(text))


def unresolved_question_tail(text):
    if not re.search(r'[？?]',text):return False
    if editorial.CONTENT_POLICY!='reference_v1':return True
    # Raw ASR can put a rhetorical “对吧？” and the next full statement in
    # one timestamped cue. Keep that cue; do not mistake an interior question
    # mark for an unanswered final question. A short “嗯/好的” is not an answer.
    after=re.split(r'[？?]',text)[-1]
    # An interior guest tag question followed by a complete short assertion
    # (“…平常心了，是吧？无所谓的。”) is not an unanswered host turn.
    # Keep the actual cue, including the tag and its original timestamp. Real
    # addressed questions and empty acknowledgements remain unresolved.
    tag=re.search(r'[，,](?:是吧|对吧)[？?]([^？?]*)$',text)
    plain=re.sub(r'[\W_]','',after)
    acknowledgement=re.fullmatch(r'(?:嗯|啊|呃|哦|好|好的|好吧|那|对|是|是的|没错|明白|知道|谢谢|感谢|了|吧|呀)+',plain)
    if (tag and not question_unit(text) and len(plain)>=4 and not acknowledgement
            and STOP.search(after)):
        return False
    return len(plain)<8 or not STOP.search(after)


DANGLING_RESTART = re.compile(r'(?:还是要|还得要|我们要|我们需要)[，,]?就是[。！!]*\s*$')


def closed_assertion_before_restart(units, j):
    """A declarative answer, followed by an abandoned restart and a new host question."""
    if editorial.CONTENT_POLICY!='reference_v1' or j+2>=len(units):return False
    answer,fragment,host=(u['text'] for u in units[j:j+3])
    if (not DANGLING_RESTART.search(fragment) or question_unit(fragment)
            or re.search(r"但是|不过|然而|除非|如果|前提|风险|不能|不要|并非|相反",fragment)
            or not question_unit(host) or question_unit(answer)):return False
    return bool(re.search(r'(?:那就是|这就是|所以说|我认为)[^？?。！!]{4,36}[，,](?:对吧|是吧)[？?]$',answer)
                and not re.search(r'为什么|怎么|是否|哪个|多少|有没有|是不是|能不能|[？?]',answer[:-3]))


def closed_guest_tag_before_next_question(units, index):
    """A source-confirmed closing assertion may share the next host cue.

    Keep the preceding complete timed guest sentence. Never include half of
    the next cue or invent an intra-cue timestamp to capture its short assent.
    A bare tag alone is still insufficient without this adjacent source text.
    """
    if index+1>=len(units):return False
    text=units[index]['text'];following=units[index+1]['text']
    if question_unit(text) or not question_unit(following):return False
    if not re.search(r'我(?:们)?[^。！？?]{0,20}(?:当[着成]|看[作成]|认为|觉得)[^。！？?]{1,24}了[，,](?:是吧|对吧)[？?]$',text):return False
    return bool(re.match(r'^(?:无所谓的|很正常的|没有变化|不会改变|并不影响|就是这样)[。！!]',following))


def narrated_opening(units):
    """Keep a dated personal account or a quoted claim with its rebuttal intact."""
    if len(units)<2:return False
    first,reply=(u['text'] for u in units[:2])
    if re.fullmatch(r'(?:[0-9]{2}|(?:19|20)[0-9]{2})年(?:的时候|那年)?[，,][^。！？?]{2,30}(?:年会|大会|论坛|会议)[，,][^。！？?]{0,6}(?:邀请|请)我[^。！？?]{1,26}(?:演讲|发言|嘉宾)[。！!]',first):
        return True
    claim=re.fullmatch(r'(?:很多人|有人|有些人)(?:都)?说[：:，,]我(?:们)?(买了不卖|长期持有|只买不卖|不炒股|不买股票)[啊呀]?[，,](?:那|这)?就是[^，。！？?]{1,10}[。！!]',first)
    return bool(claim and claim[1] in reply and re.search(r'(?:难|容易|不对|做不到|不是)[的啊吗]*[。！!]$',reply))


def speech_opening(text):
    # Headline fluency is stricter than spoken source fluency. Keep every byte
    # of a topical spoken opening, including hesitations and rhetorical 是吧.
    normalized=re.sub(r'(?:[，,]?(?:是吧|对吧)[？?])$', '。', text)
    normalized=re.sub(r'^(?:嗯|啊|呃)[，, ]*', '', normalized)
    if complete(normalized.strip('。！？!?')):
        return True
    if editorial.CONTENT_POLICY == 'reference_v1':
        if re.match(r'^(?:作为我本人|对我来说|就我自己而言)[，,](?:我)?(?:没有|不会|不想|不|是|要)',normalized) and STOP.search(normalized):
            return True
        # Spoken openings are not permanent headlines. Fillers and a natural
        # “是…的” ending must not reject an otherwise explicit subject/claim.
        # This string is classification-only: original cues remain untouched.
        spoken=re.sub(r'[啊嗯呃呀](?=[，,。！？!?])','',normalized)
        spoken=re.sub(r'(是[^，,。！？!?]{1,14})的([。！？!?]?)$',r'\1\2',spoken)
        if SPOKEN_SUBJECT.search(spoken) and complete(spoken.strip('。！？!?')):
            return True
        if SPOKEN_SUBJECT.search(spoken) and (
                re.fullmatch(r'我(?:们)?(?:为什么|为何|怎么|如何)[^。！？!?]{2,40}[？?]',spoken)
                or re.fullmatch(r'我(?:们)?(?:从来|一直|现在|就|也|都)?(?:不|不会|不想)(?:做|买|卖|投|追|碰)[^，,。！？!?]{2,12}(?:[，,](?:不做|不买|不卖|不投))?[。！!]',spoken)):
            return True
        if re.match(r'^我(?:先|再)?(?:给(?:你|大家|你们))?(?:讲|说|举).{0,4}(?:故事|例子|经历)[。！!]$',spoken):
            return True
    if re.match(r'^(?:它|他|她|这|那|因为|所以|但是|并|虽然)',normalized):
        return False
    return bool(re.match(r'^(?:我(?:们)?(?:今年|认为|今天|特别|对)|三十.{0,8}以上的人)',normalized)
        and re.search(r'医药|中药|中医|投资|创业|消费|资产|股票|行业',normalized)
        and re.search(r'有效|重要|认为|不要|别|应该|方向|增长|有|是',normalized)
        and STOP.search(normalized))


def topic_anchors(text):
    text=re.sub(r'非科技(?:股)?','',text)
    return {i for i,words in enumerate(TOPIC_ANCHORS) if any(w in text for w in words)}


def same_topic_followup(first, following):
    if NEW_SUBJECT.search(following) or TOPIC_CHANGE.search(following):
        return False
    anchors=topic_anchors(first)
    return bool(anchors and anchors & topic_anchors(following))


def declared_investment_sections(units,cues):
    """A named new sector plus an explicit personal investment stance.

    Library314 moves from tariffs to AI without announcing 换个话题. Only
    propose that original sentence boundary when a different topic precedes
    it and the speaker states a choice immediately afterwards. Mentioning a
    sector inside an example or adding a title keyword is not a boundary.
    """
    cuts=[]
    for i,u in enumerate(units):
        if not i or not re.match(r'^(?:人工智能|医药|白酒|科技|创新药|中药|房地产)(?:啊[，,]?|[，,])',u['text']):
            continue
        start=cues[u['start']]['start'];current=topic_anchors(u['text'])
        prior=''.join(v['text'] for v in units[:i] if start-cues[v['end']]['end']<=180)
        previous=topic_anchors(prior)
        if not current or not previous or current & previous:continue
        following=''.join(c['text'] for c in cues[u['start']:units[-1]['end']+1]
                          if c['start']-start<=30)
        if re.search(r'我(?:们)?(?:看好[^。！？!?]{0,20}[，,]但是我)?(?:不敢投|不投|只投|不会买|不买|不参与)',following):
            cuts.append(i)
    return cuts


def open_floor_turns(cues):
    """Only split on real cue edges with both a floor invitation and a new question."""
    for i in range(1,len(cues)-1):
        if not re.fullmatch(r'(?:大家|现场|在座的各位)(?:看一?下|看看)?还有没有(?:其他|别的|新的)?问题[，,。？? ]*',cues[i]['text'].strip()):
            continue
        if not re.fullmatch(r'[哎啊嗯好的是，, ]*(?:谢谢|感谢)林(?:总|老师)[。！!，, ]*',cues[i-1]['text'].strip()):
            continue
        if (cues[i+1]['start']-cues[i]['start']<=15 and
                re.match(r'^[嗯啊呃，, ]*(?:我想[嗯啊呃，, ]*)?(?:请教|请问|问一下)',cues[i+1]['text'])):
            yield i-1,i+1


def sentence_units(cues):
    starts={t for pair in open_floor_turns(cues) for t in pair}
    units=[]; start=0; text=''
    for i,c in enumerate(cues):
        text+=c['text']
        if STOP.search(text) or i+1 in starts:
            units.append(dict(start=start,end=i,text=text))
            start=i+1; text=''
    return units


def floor_handover_ranges(cues):
    """Observable microphone handovers, without assigning semantic approval.

    A sentence shared with the next speaker is excluded in full. Never invent
    an intra-cue timestamp to keep a few more seconds of the guest's ending.
    """
    units=sentence_units(cues)
    invitation=re.compile(r'把话筒交给|话筒交给|请.{1,12}(?:发言|谈谈|讲几句)')
    thanks=re.compile(r'(?:谢谢|感谢)(?:谢谢|感谢)?(?:我们)?[^，。！？!?]{1,10}(?:总|先生|老师|董事长)[啊，。！!,]')
    spans=[]
    for i,u in enumerate(units[:-1]):
        # A bare 有请 inside a quoted anecdote is insufficient. Require the
        # actual invitation immediately before it and an exact short cue.
        context=''.join(x['text'] for x in units[max(0,i-1):i+1])
        if not re.fullmatch(r'(?:嗯[，,。]?|好[，,。]?)*有请[。！!]',u['text'].strip()):continue
        if not invitation.search(context):continue
        for j in range(i+2,len(units)):
            if not thanks.search(units[j]['text']):continue
            # The host acknowledgement may be in the same ASR sentence as
            # the guest's final words. Retain only prior complete sentences.
            a,b=units[i+1]['start'],units[j-1]['end']
            spans.append((a,b))
            break
    return spans


def refers_to_previous_answer(text):
    """A pointer or a bare list continuation cannot introduce its own subject."""
    plain=re.sub(r'^(?:[啊嗯呃哦][，,、 ]*)+','',text)
    return bool(re.match(
        r'^(?:这|那)(?:就)?是(?:产生|形成|导致|造成|带来|决定|影响).{1,22}的(?:一种|一个|主要|关键|根本)?(?:基因|因素|条件|原因|基础|前提|结果)'
        r'|^还有一(?:个|点|条)就是(?:我们说的)?[，, ]*(?:就是)?[。！!]$'
        r'|^(?:和|跟|与).{1,14}(?:有关|有关系)[，,。]',plain))


def audience_handoffs(units,cues):
    """Locate a host calling on a raised hand followed by a new greeting."""
    by_start={u['start']:i for i,u in enumerate(units)}
    result=[(by_start[a],by_start[b]) for a,b in open_floor_turns(cues)
            if a in by_start and b in by_start]
    for i,u in enumerate(units):
        if not re.search(r'手举(?:的|得)?(?:很|最|比.{1,4})?高|举手的(?:这|那)?位|请.{0,6}举手的',u['text']):
            continue
        for t in range(i+1,min(i+4,len(units))):
            if cues[units[t]['start']]['start']-cues[u['start']]['start']>15:break
            if re.match(r'^[啊嗯好，, ]*[一-鿿]{0,3}(?:老师|总)(?:您|你)?好[，,。！!]',units[t]['text']):
                result.append((i,t))
                break
    return result


def boundary_error(cues,pick):
    """Apply observable boundaries to model/cache candidates too.

    Same-topic follow-up Q&A is allowed when its answer is retained. A host's
    preamble alone cannot supply the missing seconds of the preceding answer.
    This is a structural check, not a claimed semantic-model approval.
    """
    from speaker_attribution import selection_error
    attribution_error=selection_error(cues,pick)
    if attribution_error:return attribution_error
    full_units=sentence_units(cues)
    for host,guest in audience_handoffs(full_units,cues):
        if pick['start']<full_units[guest]['start'] and pick['end']>=full_units[host]['start']:
            return '选段带入换人提问的主持人点名，须在交接前结束或从新提问完整起句开始'
    for q,u in enumerate(full_units):
        if (q and full_units[q-1]['end']==pick['end'] and question_unit(u['text'])
                and host_premise_start(full_units,cues,q) is not None):
            return '片尾带入下一问的主持人背景句，缺少问题和回答'
    for q,u in enumerate(full_units):
        if u['start']!=pick['start']:continue
        if q and refers_to_previous_answer(u['text']):
            return '选段起句只有承接语或指代上文的判断，须从交代对象的完整原句开始'
        if (question_unit(u['text']) or BACKREF_QUESTION.search(u['text'])) and host_premise_start(full_units,cues,q) is not None:
            return '选段省略了主持人明确的提问前提；须从原始背景句开始，不以指代问题开场'
        break
    selected=cues[pick['start']:pick['end']+1]
    units=sentence_units(selected)
    if declared_investment_sections(units,selected):
        return '选段跨入明确新行业及个人投资表态；在原始话题句界分开，避免标题后半段才出现'
    for i,u in enumerate(units):
        if i and SELF_TOPIC_SECTION.fullmatch(u['text']):
            return '选段跨入讲者明确自问自答的新章节；须在原始句界分开，不能拼接不同主题'
        if i and SUMMARY_SECTION.search(u['text']):
            return '选段跨入明确的总结章节；在原声边界分开，不能把总结开头接在上一段结论后'
        if promotional_cta(u['text']):return '选段包含原片带货收尾，须在原始句界结束，不能保留小黄车广告'
        if OUTRO.search(u['text']):return '选段包含主持人结束语，不能当作嘉宾回答凑时长'
        if i and TOPIC_CHANGE.search(u['text']):return '选段跨越明确的换题语，须按完整话题重新选择'
        if FOLLOWUP.search(u['text']) or (i and HOST_BRIDGE.search(u['text'])):
            question=next((j for j in range(i,len(units)) if question_unit(units[j]['text'])),None)
            if question is None or question==len(units)-1:
                return '片尾带入下一问的铺垫却没有回答，不能借主持人问题凑时长'
    return None


# Conservative head trim for new automatic Q&As. No search for a topic
# keyword: the entire discarded prefix must be free of content.
_HESITATION = re.compile(r'(?:嗯|啊|呃|哦|哎|唉|好的){1,8}')


def _empty_prefix(text):
    plain=re.sub(r'[，,。：: ]','',text)
    return _HESITATION.fullmatch(plain)


def _lead_time(left, right):
    # Keep 80–160 ms of the observed pause before the retained speech.
    return round(right-min(0.16,(right-left)/2),6)


def _question_head(row, following):
    """Return (cue offset, retained cue) or decline the edit."""
    text=row['text']
    if len(text)>64 or not text or text[0] not in '嗯啊呃哦哎唉好':
        return None
    # Whole cues and word-aligned prefixes share the same punctuation rule.
    # Never interpolate a cut within a word or a zero-duration ASR token.
    if text[-1] in '，,。：:' and _empty_prefix(text):
        if following['start']-row['end']>=0.16-1e-6:
            return 1,dict(following,start=_lead_time(row['end'],following['start']))
        return None
    words=row.get('caption_chars')
    if not isinstance(words,(tuple,list)) or len(words)!=len(text):
        return None
    last=row['start']
    try:
        for expected,(ch,start,end) in zip(text,words):
            if ch!=expected or not last<=start<=end<=row['end']:
                return None
            last=end
    except (ValueError,TypeError):
        return None
    for i in range(len(text)-1,0,-1):
        if text[i-1] not in '，,：:' or not _empty_prefix(text[:i]):
            continue
        _,start,end=words[i]
        if start-words[i-1][2]<0.16-1e-6 or end<=start:
            continue
        return 0,dict(row,start=_lead_time(words[i-1][2],start),
                      text=text[i:],caption_chars=words[i:])
    return None


def prepare_question_openings(cues, picks, diagnostics, is_quiet):
    """Keep raw ASR immutable. Apply one edit before visual and story review."""
    if editorial.CONTENT_POLICY!='reference_v1':
        return cues,picks
    edited=list(cues)
    result=list(picks)
    for n,pick in enumerate(picks):
        if pick.get('selection_method')!='source_question_answer_v2':
            continue
        a,b=pick['start'],pick['end']
        if a>=b:
            continue
        proposal=_question_head(cues[a],cues[a+1])
        if proposal is None:
            continue
        offset,head=proposal
        start=a+offset
        if any(q['start']<=start and q['end']>=a for i,q in enumerate(picks) if i!=n):
            continue
        elapsed=head['start']-cues[a]['start']
        if not 0.4<=round(elapsed,6)<=6 or cues[b]['end']-head['start']<editorial.MIN_SECONDS:
            continue
        if not re.match(r'[\u4e00-\u9fffA-Za-z0-9]',head['text']):
            continue
        candidate=dict(pick,start=start)
        trial=list(cues)
        trial[start]=head
        text=''.join(c['text'] for c in trial[start:b+1])
        question=re.match(r'^[^。！？!?]+[？?]',text)
        if (not question or len(question.group())<7
                or not re.search(r'您|请问|请教|如何|怎么看|怎样|哪些|什么|为何|是否|会不会|能不能|有没有',
                                 question.group()[:36])
                or re.match(r'^(?:嗯|啊|哎|哦|呃|所以|但是|这一点|这个问题|这方面)',text)
                or editorial.transcript_integrity_error(text)
                or boundary_error(trial,candidate)):
            continue
        if not is_quiet(head['start']):
            diagnostics.setdefault('opening_audio_fallback',[]).append(a)
            continue
        edited[start]=head
        result[n]=candidate
        diagnostics.setdefault('opening_changes',[]).append(dict(
            original=[a,b],selected=[start,b],old_time=cues[a]['start'],new_time=head['start'],
            removed=cues[a]['text'] if start>a else cues[a]['text'][:-len(head['text'])]))
    if 'opening_changes' in diagnostics:
        diagnostics['picks']=result
    return edited,result


def opening_bonus(cues, pick):
    """Rank intact answers. No cuts, generated cold open or attribution inference."""
    first = pick['start']
    deadline = cues[first]['start'] + 8
    opening = []
    for i in range(first, pick['end']+1):
        if cues[i]['start'] >= deadline:
            break
        opening.append(cues[i]['text'])
    text = ''.join(opening)
    specific = re.search(r'港股|可转债|杠杆|白酒|中药|医药|牙科|眼科|券商|茅台|股息|估值|分红|现金流|新能源|老龄化|垄断|核心资产|利润|满仓|股价|股票|牛市|股市|消费|龙头|泡沫|风险|点位|银行|需求|市盈率|(?<![a-z])pe(?![a-z])', text, re.I)
    if specific:
        return 3
    if re.search(r'大家好|最后一个问题|聊一聊|跟大家分享|今天的主题|直播之前|主办方|这个板块|您对这个怎么看',text):
        return -2
    return 0


def broken_timing_inside_sentence(unit,cues):
    """A missing ASR window or a split demonstrative cannot be re-timed."""
    for i in range(unit['start'],unit['end']):
        left,right=cues[i],cues[i+1]
        if right['start']-left['end']>=20:
            return True
        if right['start']-left['end']<3:continue
        before=left.get('caption_chars') or []
        after=right.get('caption_chars') or []
        if not before or not after:continue
        a,b=before[-1],after[0]
        if (len(a)==len(b)==3 and a[0] in ('这','那') and b[0]=='个'
                and left['text'].endswith(a[0]) and right['text'].startswith(b[0])
                and b[1]-a[1]>=6 and a[2]-a[1]>=2):
            return True
    return False


def select(cues, limit=2, whole_source=False, diagnostics=None, *, prefer_complete=False):
    units=sentence_units(cues)
    # A host's closing narration is not the guest's final answer. It must not
    # turn a short farewell into a 120-second "guest" clip.
    end=next((i for i,u in enumerate(units) if OUTRO.search(u['text']) or promotional_cta(u['text'])
              or i>0 and PROMOTIONAL_REINTRO.search(u['text'])),len(units))
    natural_end=(end<len(units) or bool(whole_source and units and units[-1]['end']==len(cues)-1))
    units=units[:end]
    questions=[i for i,u in enumerate(units) if question_unit(u['text'])
               or BACKREF_QUESTION.search(u['text']) and host_premise_start(units,cues,i) is not None]
    # Adjacent questions from the same interviewer turn belong together.
    starts=[i for k,i in enumerate(questions) if k==0 or
            (i>questions[k-1]+1 and not all(re.search(r'[？?]$',units[t]['text'])
                for t in range(questions[k-1]+1,i)))]
    # Keep a host's lead-in with that question, not with the preceding answer.
    # A recap inside a sentence unit may share a raw ASR cue with the
    # preceding answer. Do not invent an intra-cue time or move the guest's
    # conclusion into the next question. That mixed unit cannot end a clip.
    leadin=re.compile(r'采访您|^我们看其实|^那我们知道林|^那这个.{0,20}(?:问题|行业|个股)|^'+HOST_RECAP)
    question_starts=list(starts)
    from speaker_attribution import named_handoffs
    handoff_cues={row['cue'] for row in named_handoffs([c['text'] for c in cues])}
    for k,q in enumerate(question_starts):
        lower=(question_starts[k-1]+1 if k else 0)
        premise=host_premise_start(units,cues,q,lower)
        if premise is not None:starts[k]=premise
        for t in range(max(lower,q-3),q):
            if leadin.search(units[t]['text']) and not question_unit(units[t]['text']):
                starts[k]=t;break
        # Keep the named hand-off's premise with its actual question. Real
        # source8 says 林总之前...四千五百点 before asking 您的这个观点...;
        # starting at that second sentence loses the numerical premise.
        named=[t for t in range(max(lower,q-3),q+1)
               if any(units[t]['start']<=c<=units[t]['end'] for c in handoff_cues)
               and cues[units[q]['start']]['start']-cues[units[t]['start']]['start']<=30
               and not any(question_unit(units[j]['text']) for j in range(t,q))]
        if named:starts[k]=min(starts[k],max(named))
    investment_sections=declared_investment_sections(units,cues) if editorial.CONTENT_POLICY=='reference_v1' else []
    handovers=audience_handoffs(units,cues)
    for host,guest in handovers:
        # Keep the new speaker's original premise with their nearby question.
        # Never borrow from the previous answer to meet minimum duration.
        for k,q in enumerate(question_starts):
            if q<guest:continue
            if (guest<=starts[k] and q-guest<=3
                    and cues[units[q]['start']]['start']-cues[units[guest]['start']]['start']<=60
                    and (not k or question_starts[k-1]<guest)):
                starts[k]=guest
            break
    transitions=sorted(set(investment_sections+[host for host,_ in handovers]+[i for i,u in enumerate(units) if TRANSITION.search(u['text']) or SUMMARY_SECTION.search(u['text'])]))
    options=[]
    if diagnostics is not None:
        diagnostics.update(selector_version=VERSION,cue_count=len(cues),sentence_count=len(units),
            question_count=len(questions),whole_source=whole_source,natural_end=natural_end,
            candidates=[])
    def reject(kind,a,b,reason):
        if diagnostics is not None:
            diagnostics['candidates'].append(dict(kind=kind,start=cues[a]['start'],
                end=cues[b]['end'],duration=round(cues[b]['end']-cues[a]['start'],3),reason=reason))
    turn_ends=[]
    recovered_stops=set()
    for k,i in enumerate(starts):
        j=(starts[k+1]-1 if k+1<len(starts) else len(units)-1 if natural_end else None)
        if j is None:
            turn_ends.append(None);continue
        j=min([j]+[t-1 for t in transitions if i<t<=j])
        j=min([j]+[t-1 for t in range(i+1,j+1) if HOST_BRIDGE.search(units[t]['text'])])
        # Only propose the continuous, complete answer before the damaged
        # sentence. Do not move timestamps or splice the two sides together.
        if editorial.CONTENT_POLICY=='reference_v1':
            for t in range(i+2,j+1):
                if not broken_timing_inside_sentence(units[t],cues):continue
                stop=units[t-1]
                retained=cues[units[i]['start']:stop['end']+1]
                if (not any(c['end']<=c['start'] and len(re.sub(r'\W','',c['text']))>1 for c in retained)
                        and not unresolved_question_tail(stop['text'])
                        and STOP.search(stop['text'])
                        and cues[stop['end']]['end']-cues[units[i]['start']]['start']>=editorial.MIN_SECONDS):
                    j=t-1
                break
        while j>i and (HOST_BRIDGE.search(units[j]['text'])
                or re.search(r'谢谢|感谢|祝愿|再见',units[j]['text'])
                or INCOMPLETE_TAIL.search(units[j]['text'])):j-=1
        if (j>i+1 and closed_assertion_before_restart(units,j-1)
                and cues[units[j]['start']]['start']-cues[units[j-1]['end']]['end']>=.35):
            j-=1
            recovered_stops.add(j)
        turn_ends.append(j)
    spans=[(i,turn_ends[k]) for k,i in enumerate(starts)]
    for k,i in enumerate(starts):
        # Preserve the individual answers. For long interviews also offer a
        # continuous answer + explicit follow-up, never an industry match alone.
        own_end=turn_ends[k]
        if own_end is None:continue
        own_seconds=cues[units[own_end]['end']]['end']-cues[units[i]['start']]['start']
        standalone=own_seconds>=editorial.MIN_SECONDS
        if standalone and (not prefer_complete or own_seconds>=120):
            continue
        anchor=''.join(u['text'] for u in units[i:question_starts[k]+1])
        for n in range(k+1,min(len(starts),k+5)):
            q=starts[n]
            # Include immediately preceding host context in the comparison,
            # but never include that preamble as the previous answer's ending.
            following=''.join(u['text'] for u in units[q:question_starts[n]+1])
            for t in range(max(starts[n-1]+1,q-2),q):
                if re.match(r'^(?:那这个|那我们|那所以|但是我们|我们看|那林总)',units[t]['text']):
                    following=units[t]['text']+following
            if not same_topic_followup(anchor,following):break
            if standalone:
                # No skipped turns, introductions, abrupt cuts or a new subject.
                if (n!=k+1 or q!=own_end+1 or
                        not re.match(r'^(?:那|那么|刚才您|您刚才|您提到|您说的|再追问)',units[q]['text'])
                        or topic_anchors(following)-topic_anchors(anchor)):
                    break
            j=turn_ends[n]
            if j is None or any(i<t<=q for t in transitions):break
            seconds=cues[units[j]['end']]['end']-cues[units[i]['start']]['start']
            if seconds>330:break
            if standalone and (seconds<120 or
                    cues[units[j]['end']]['end']-cues[units[q]['start']]['start']>=120):
                break
            spans.append((i,j))
    for i,j in spans:
        if j is None:continue
        if (j<=i or question_unit(units[j]['text']) or (unresolved_question_tail(units[j]['text'])
                and not closed_guest_tag_before_next_question(units,j) and j not in recovered_stops)):continue
        a,b=units[i]['start'],units[j]['end']
        duration=cues[b]['end']-cues[a]['start']
        if not editorial.MIN_SECONDS<=duration<=330:
            reject('question_answer',a,b,f'duration_outside_{editorial.MIN_SECONDS:g}_330');continue
        boundary_issue=boundary_error(cues,dict(start=a,end=b))
        if boundary_issue:
            reject('question_answer',a,b,boundary_issue);continue
        text=''.join(c['text'] for c in cues[a:b+1])
        if editorial.transcript_integrity_error(text):
            reject('question_answer',a,b,'transcript_integrity');continue
        quotes=quote_candidates(text)
        if not quotes and editorial.CONTENT_POLICY!='reference_v1':
            reject('question_answer',a,b,'no_supported_title_quote');continue
        # A complete Q&A need not contain a ready-made short headline. It will
        # still pass the independent title reader/writer and all media gates.
        # Prefer literal quote opportunities, but do not confuse their absence
        # with missing source context.
        options.append((max(map(score,quotes),default=0),dict(start=a,end=b,score=7,
            reason='保留原始提问和其后连续回答；未声称模型语义审核通过',
            selection_method='source_question_answer_v2')))
    # Short, uninterrupted source speeches need no invented interviewer.
    # Only the actual source end or an explicit topic change closes a speech;
    # a 3-minute chunk edge or a row crossing 120s never does. Question-bearing
    # sections stay on the Q&A path above, so they cannot borrow another answer.
    self_sections=[i for i,u in enumerate(units) if SELF_TOPIC_SECTION.fullmatch(u['text'])]
    cuts=sorted(set([0]+investment_sections+self_sections+[i for i,u in enumerate(units) if
        TOPIC_CHANGE.search(u['text']) or SPEECH_CHANGE.search(u['text'])
        or KEYNOTE_SECTION.search(u['text']) or SUMMARY_SECTION.search(u['text'])]))
    # A short/medium source may start with an answer dependent on a missing
    # question. Propose the first self-contained sentence in its opening,
    # retaining everything afterwards up to the original natural end. Never
    # pick a late punchline or join separate topics to reach a duration floor.
    if (editorial.CONTENT_POLICY=='reference_v1' and whole_source and natural_end
            and units and not questions and len(cuts)==1
            and cues[units[-1]['end']]['end']-cues[units[0]['start']]['start']<=330
            and not speech_opening(units[0]['text'])
            and not contextual_self_answer(units,cues,0)):
        # Several short ASR sentences/fillers can precede the first complete
        # opening. Keep the existing 20-second budget, not an unrelated
        # two-sentence cap (real sources63/82 had a valid fourth sentence).
        for i in range(1,len(units)):
            if cues[units[i]['start']]['start']-cues[units[0]['start']]['start']>20:
                break
            opening=units[i]['text']
            if (cues[units[i]['start']]['start']-cues[units[0]['start']]['start']<=20
                    and SPOKEN_SUBJECT.search(opening)
                    and not re.match(r'^(?:人家|他们|这些|那些|这个|那个)',opening)
                    and speech_opening(opening)):
                cuts=[i];break
    for k,i in enumerate(cuts):
        if k+1<len(cuts):j=cuts[k+1]-1
        elif natural_end:j=len(units)-1
        else:continue
        while j>i and (re.fullmatch(r'(?:好吧[，,]?|好的[，,]?|啊[，,]?)*(?:谢谢|感谢)(?:林总|大家|您)?[。！!]*',units[j]['text'])
                or INCOMPLETE_TAIL.search(units[j]['text'])):j-=1
        if j<=i or any(i<=q<=j for q in questions):continue
        if not (whole_source or i>0):continue
        if not (SPEECH_CHANGE.search(units[i]['text']) or
                KEYNOTE_SECTION.search(units[i]['text']) or
                i in self_sections or
                (whole_source and natural_end and i==0 and len(cuts)==1 and editorial.CONTENT_POLICY=='reference_v1' and narrated_opening(units)) or
                speech_opening(units[i]['text']) or i in investment_sections or
                (whole_source and editorial.CONTENT_POLICY=='reference_v1' and contextual_self_answer(units,cues,i))):continue
        if unresolved_question_tail(units[j]['text']) or HOST_BRIDGE.search(units[j]['text']):continue
        a,b=units[i]['start'],units[j]['end']
        duration=cues[b]['end']-cues[a]['start']
        maximum=720 if whole_source and editorial.CONTENT_POLICY=='reference_v1' else 330
        if not editorial.MIN_SECONDS<=duration<=maximum:
            reject('speech',a,b,f'duration_outside_{editorial.MIN_SECONDS:g}_{maximum}');continue
        text=''.join(c['text'] for c in cues[a:b+1])
        if editorial.transcript_integrity_error(text) or boundary_error(cues,dict(start=a,end=b)):continue
        quotes=quote_candidates(text)
        if not quotes and editorial.CONTENT_POLICY!='reference_v1':continue
        options.append((max(map(score,quotes),default=0),dict(start=a,end=b,score=7,
            reason='保留源片完整连续陈述及自然句界；未声称模型语义审核通过',
            selection_method='source_continuous_speech_v1')))
    # Shareholder meetings use microphone handovers, not interview questions.
    # Source67 previously lost the whole 228s statement because neither the
    # opening host invitation nor the closing acknowledgement was recognized.
    # Offer this exact continuous range to the same argument/face/title gates.
    if whole_source and editorial.CONTENT_POLICY=='reference_v1':
        for a,b in floor_handover_ranges(cues):
            duration=cues[b]['end']-cues[a]['start']
            if not editorial.MIN_SECONDS<=duration<=330:continue
            text=''.join(c['text'] for c in cues[a:b+1])
            if editorial.transcript_integrity_error(text) or boundary_error(cues,dict(start=a,end=b)):continue
            quotes=quote_candidates(text)
            options.append((max(map(score,quotes),default=0),dict(start=a,end=b,score=7,
                reason='明确交接话筒后至主持人致谢前的完整句；仍需观点与身份审核',
                selection_method='source_floor_handover_v1')))
    # limit=None exposes every structurally valid interval to picture ranking.
    # Never change an answer boundary merely to fit a cleaner frame.
    ranked=[dict(p,editorial_rank=rank) for rank,(_,p) in
            enumerate(sorted(options,key=lambda x:x[0]+opening_bonus(cues,x[1]),reverse=True))]
    selected=sorted(ranked[:limit],key=lambda p:p['start'])
    if diagnostics is not None:
        diagnostics.update(accepted=len(selected),picks=selected,
            outcome='selected' if selected else 'no_structural_candidate')
    return selected
