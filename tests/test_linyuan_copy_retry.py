"""Offline worker checks. No pulls, model services or online reviews."""
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import linyuan_copy_retry as retry
import produce_cn as p
import title_rewrite as editor

QUOTE = '买股票就是买企业的未来'
REASON = '标题和封面都准确表达买股票就是买企业的未来'


class CopyRetryTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.request = dict(cues=[dict(text='请问您怎么看？'), dict(text=QUOTE + '。')],
                            sel=[1], speaker='林园', occasion='访谈', suffix='_2',
                            existing_titles=[], require_quote=True, source_sha256='a'*64,
                            story_evidence=None)
        self.save()
        env = dict(LINYUAN_COPY_RETRY_WORKER='1', LINYUAN_AUTOMATIC_ONLY='true',
                   TEXT_BACKEND='local', LOCAL_LLM_MODEL='Qwen4', LOCAL_LLM_DIGEST='b'*64,
                   LOCAL_LLM_SERVER_DIR='server', LOCAL_LLM_URL='http://127.0.0.1:8080',
                   OLLAMA_HOST='http://invalid.example')
        self.start(patch.dict(os.environ, env, clear=True))
        self.start(patch.object(urllib.request, '_opener', None))
        self.warm = self.start(patch.object(retry.prepare, 'warm', side_effect=self.warmup))
        self.start(patch.multiple(p, LOCAL_LLM_MODEL=retry.PREVIOUS_MODEL,
                                 LOCAL_LLM_DIGEST=retry.DIGEST, TEXT_BACKEND='local',
                                 LOCAL_LLM_URL=retry.HOST+'/api/chat'))
        self.start(patch.object(p, 'LLM_CACHE_DIR', None))
        self.http = self.start(patch.object(urllib.request, 'urlopen', side_effect=AssertionError('No live calls')))
        self.generate = self.start(patch.object(editor, 'generate', side_effect=self.draft))
        self.original = p.copywrite
        self.copy = self.start(patch.object(p, 'copywrite', wraps=self.original))

    def start(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def save(self):
        (self.work / 'request.json').write_text(json.dumps(self.request), encoding='utf-8')

    def warmup(self, model):
        self.assertEqual(model, 'qwen3.5:9b')
        self.assertEqual(os.environ['OLLAMA_HOST'], 'http://127.0.0.1:11434')
        for key in ('LOCAL_LLM_MODEL', 'LOCAL_LLM_DIGEST', 'LOCAL_LLM_URL', 'LOCAL_LLM_SERVER_DIR'):
            self.assertNotIn(key, os.environ)
        return retry.DIGEST, 'Q4_K_M'

    def draft(self, transcript, *args, **kwargs):
        item = dict(title='林园：'+QUOTE, cover_title=QUOTE, subject='股票', evidence=[QUOTE])
        review = dict(method='cpu_text_review', appeal=4, reason=REASON,
                      **{key: True for key in editor.CHECKS})
        return editor._package(item, transcript, review, [item])

    def test_complete_copy_and_isolation(self):
        base = p.BASE
        retry.run(self.work)
        self.assertEqual(p.BASE, base)
        self.assertEqual(p.LLM_CACHE_DIR, self.work / '.llm_cache')
        self.copy.assert_called_once_with(work=self.work, api_key='', **self.request)
        self.assertEqual(os.environ['LOCAL_LLM_DIGEST'], retry.DIGEST)
        self.assertEqual(os.environ['LOCAL_LLM_URL'], retry.HOST + '/api/chat')
        self.assertFalse((self.work / 'result.tmp').exists())
        result = json.loads((self.work / 'result.json').read_text(encoding='utf-8'))
        self.assertEqual(result['copy_identity']['model_digest'], retry.DIGEST)
        self.assertEqual(result['title_rewrite']['review']['method'], 'cpu_text_review')
        self.assertEqual(result['cover_title'], QUOTE)

    def test_existing_literal_review(self):
        def quote(transcript, speaker, existing, **kwargs):
            return editor._extractive(transcript, speaker, existing, guest_passages=[transcript],
                reviewer=kwargs['structured_model'])
        self.generate.side_effect = quote
        raw = json.dumps(dict(reviews=[dict(index=0, title_readable=True, cover_readable=True,
                                            same_claim=True, reason=REASON)]))
        self.http.side_effect = None
        self.http.return_value = io.BytesIO(json.dumps(dict(model=retry.PREVIOUS_MODEL,
            done=True, done_reason='stop', message=dict(content=raw))).encode())
        retry.run(self.work)
        self.assertEqual(self.http.call_args.args[0].full_url, retry.HOST + '/api/chat')
        cached, = (self.work / '.llm_cache').glob('*.json')
        self.assertEqual(json.loads(cached.read_text())['model_digest'], retry.DIGEST)
        self.assertEqual((self.work / 'title_response_2-1.txt').read_text(), raw)
        result = json.loads((self.work / 'result.json').read_text(encoding='utf-8'))
        self.assertEqual(result['title_rewrite']['review']['method'], 'source_quote')

    def rejected(self):
        with self.assertRaises(ValueError):
            retry.run(self.work)
        self.assertFalse((self.work / 'result.json').exists())

    def test_automatic_only(self):
        for key, value in [('LINYUAN_COPY_RETRY_WORKER','0'), ('LINYUAN_AUTOMATIC_ONLY','false'),
                           ('TEXT_BACKEND','siliconflow'), ('LINYUAN_TITLE_HANDOFF','old'),
                           ('LINYUAN_TITLE_HANDOFF_MODEL_DIGEST','a'*64), ('REVIEWED_PARTS','1')]:
            with self.subTest(key=key), patch.dict(os.environ, {key:value}):
                self.rejected()
        self.warm.assert_not_called()

    def test_no_manual_inputs_or_escaped_paths(self):
        for key, value in [('reviewed_title','审批'), ('reviewed_cover','审批'),
                           ('prefer_reviewed_quote',True), ('suffix','/../../x'), ('sel',[-1])]:
            with self.subTest(key=key), patch.dict(self.request, {key:value}):
                self.save()
                self.rejected()
        self.warm.assert_not_called()

    def test_no_stale_copy(self):
        (self.work / 'copywrite_2.json').write_text('{}')
        self.rejected()
        self.warm.assert_not_called()

    def test_wrong_digest_or_quant(self):
        for pair in [('a'*64,'Q4_K_M'), (retry.DIGEST,'Q8_0')]:
            self.warm.side_effect = None
            self.warm.return_value = pair
            self.rejected()
        self.copy.assert_not_called()

    def test_tampered_title_or_review(self):
        for field, value in [('title','林园：其他内容'), ('title_quality_verified',False),
                             ('cover_title','修改封面'), ('copy_identity',{})]:
            with self.subTest(field=field):
                self.copy.side_effect = lambda **kw: {**self.original(**kw), field:value}
                self.rejected()
                (self.work / 'copywrite_2.json').unlink()

    def test_model_failure_no_result(self):
        self.generate.side_effect = ValueError('unreviewed')
        with self.assertRaises(p.EditorialReviewUnavailable):
            retry.run(self.work)
        self.assertFalse((self.work / 'result.json').exists())


if __name__ == '__main__':
    unittest.main()
