"""Person-specific discovery policy; source metadata is never media permission."""
from dataclasses import dataclass
from pathlib import Path
import json
import re

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / 'source_profiles'
NON_MEDIA = re.compile(
    r'纯音频|纯录音|会议录音|音频版|录音版|文字版|图文|解读|解说|点评|'
    r'AI生成|AI合成|人物传记|语录合集|有声书|audiobook|reaction video|'
    r'audio.only|AI.generated|AI.voice', re.I)
SPEECH = re.compile(r'完整|访谈|实录|演讲|全程|发言|现场|对话|采访|股东会|'
                    r'股东大会|专访|问答|interview|conversation|Q&A|annual meeting|'
                    r'lecture|speech|remarks|commencement', re.I)
SLUG = re.compile(r'[a-z][a-z0-9_-]{0,39}\Z')
QUERY_KEYS = ('queries','long_queries','archive_queries','interview_queries','broad_archive_queries')


@dataclass(frozen=True)
class SourceProfile:
    id: str
    display_name: str
    source_language: str
    native_adapter: str
    aliases: tuple[str, ...]
    excluded_authors: tuple[str, ...]
    excluded_owner_mids: tuple[int, ...]
    queries: tuple[str, ...]
    long_queries: tuple[str, ...]
    archive_queries: tuple[str, ...]
    interview_queries: tuple[str, ...]
    broad_archive_queries: tuple[str, ...]

    def non_media(self, title):
        return bool(NON_MEDIA.search(title or ''))

    def title_allowed(self, title):
        if not isinstance(title, str) or self.non_media(title):
            return False
        return any(re.search(r'(?<![A-Za-z])' + re.escape(a) + r'(?![A-Za-z])', title, re.I)
                   if a.isascii() else a in title for a in self.aliases)

    def author_allowed(self, author, owner_mid=None):
        return bool(isinstance(author, str) and author.strip()
                    and author.strip() not in self.excluded_authors
                    and owner_mid not in self.excluded_owner_mids)

    def speaker_title_hint(self, title):
        # A title hint is not verification of the speaker's actual voice.
        return self.title_allowed(title) and bool(SPEECH.search(title))


def load_source_profile(profile_id):
    if not isinstance(profile_id, str) or not SLUG.fullmatch(profile_id):
        raise ValueError('invalid source profile id')
    path = PROFILE_DIR / (profile_id + '.json')
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError('unknown source profile')
    data = json.loads(path.read_text())
    expected = {'id','display_name','source_language','native_adapter','aliases','excluded_authors','excluded_owner_mids',*QUERY_KEYS}
    if set(data) != expected or data['id'] != profile_id:
        raise ValueError('invalid profile fields')
    for name in ('aliases','excluded_authors',*QUERY_KEYS):
        values = data[name]
        if (not isinstance(values,list) or not values or len(set(values)) != len(values)
                or not all(isinstance(v,str) and v.strip() == v and 1 <= len(v) <= 120 for v in values)):
            raise ValueError('invalid profile list: '+name)
    if (data['source_language'],data['native_adapter']) not in {('zh','linyuan-cn'),('en','bilingual-existing')}:
        raise ValueError('unsupported source language/adapter pair')
    if data['display_name'] not in data['aliases']:
        raise ValueError('display name must be an alias')
    mids=data['excluded_owner_mids']
    if not isinstance(mids,list) or not all(type(mid) is int and mid > 0 for mid in mids):
        raise ValueError('invalid excluded owner ids')
    return SourceProfile(**{k: tuple(v) if isinstance(v,list) else v for k,v in data.items()})


def require_review_workspace(base, profile):
    base = Path(base)
    resolved = base.resolve()
    if base.is_symlink() or resolved == ROOT.parent or ROOT.parent in resolved.parents:
        raise ValueError('review workspace must be outside the production checkout')
    marker = resolved / '.source-profile-review.json'
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('missing isolated review workspace marker')
    if json.loads(marker.read_text()) != {'schema':1,'profile':profile.id,'production_enabled':False}:
        raise ValueError('review workspace profile mismatch')
    if any(p.is_symlink() for p in resolved.rglob('*')):
        raise ValueError('symlinked review workspace not allowed')
    return resolved
