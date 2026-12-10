"""op209: reading tasks are split by the request body their images need, not tokens only.

Before: 28 full-page scans of one PDF (55.5 MB of base64, measured on the production
file) landed in ONE reading task because the planner counted 1536 tokens per image
whatever its size; reader_images() then refused that request before sending
(reading_visual_transport_limit), so the material failed on every retry.

These tests drive the real prepare_reading() and the real reader_images().
"""
import hashlib
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from services import wuyu_reading_visuals as visuals
from services.wuyu_errors import PipelineError
from services.wuyu_reading import _reader_task, _segment_visuals, prepare_reading

BRIEF = {'topic': 't', 'creation_kind': 'deck', 'page_count': 10}


def scan(path, seed, width, height):
    """Scanned-page-like PNG: noise does not compress, so the JPEG preview stays big."""
    rng = random.Random(seed)
    small = Image.frombytes('RGB', (width // 8, height // 8),
                            bytes(rng.getrandbits(8) for _ in range(width // 8 * height // 8 * 3)))
    small.resize((width, height), Image.Resampling.NEAREST).save(path, 'PNG')
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def material(root, pages, width, height, flat=False):
    assets = []
    for page in pages:
        path = os.path.join(root, 'p%d.png' % page)
        if flat:
            Image.new('RGB', (width, height), (page, 90, 160)).save(path)
            digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        else:
            digest = scan(path, page, width, height)
        assets.append({'id': 'pdf:p%d:%s' % (page, digest[:16]), 'path': path, 'sha256': digest,
                       'caption': '', 'figure_label': '', 'nearby_text': '', 'source': {'page': page}})
    return {'id': 'm', 'filename': '任务书.pdf', 'role': 'material', 'status': 'completed', 'sha256': 'x', 'text': '',
            'chunks': [{'id': 'c%d' % p, 'text': '第%d页 课题任务 正文内容' % p, 'source': {'page': p}} for p in pages],
            'source_assets': assets}


class PlanSplitTests(unittest.TestCase):
    def setUp(self):
        visuals._TRANSPORT_COST.clear()
        self.root = tempfile.mkdtemp(prefix='op209-')
        self.config = {'UPLOAD_FOLDER': self.root, 'WUYU_PLANNER_MODEL': 'deepseek-v4.1-flash',
                       'WUYU_PLANNER_OUTPUT_TOKENS': 32768}
        env = mock.patch.dict(os.environ, {'WUYU_READING_BATCH_TOKENS': '800000'})
        env.start();self.addCleanup(env.stop)

    def plan(self, item, budget=None):
        if budget is None:
            return prepare_reading([item], BRIEF, self.config)
        with mock.patch.object(visuals, 'visual_transport_budget', return_value=budget):
            return prepare_reading([item], BRIEF, self.config)

    def sent_bytes(self, task):
        return sum(visuals.visual_transport_cost(a, self.config) for a in task.get('visual_inputs', []))

    def test_scan_heavy_pdf_is_split_and_every_request_can_actually_be_sent(self):
        item = material(self.root, range(1, 13), 1400, 1980)
        one = visuals.visual_transport_cost(item['source_assets'][0], self.config)
        budget = one * 4 + one // 2          # room for 4 page images per request
        plan = self.plan(item, budget)
        self.assertGreaterEqual(len(plan['tasks']), 3)
        for task in plan['tasks']:
            self.assertLessEqual(self.sent_bytes(task), budget)
            with mock.patch.object(visuals, 'visual_transport_budget', return_value=budget):
                images = visuals.reader_images(task, self.config)   # the real dispatch guard
            self.assertEqual(len(images), len(task['visual_inputs']))
        sent = [a['id'] for t in plan['tasks'] for a in t['visual_inputs']]
        self.assertEqual(sorted(sent), sorted(a['id'] for a in item['source_assets']))  # each page once
        self.assertEqual(len(sent), len(set(sent)))

    def test_without_the_split_the_same_material_fails_at_dispatch(self):
        """Proves the test above exercises the production failure, not a toy case."""
        item = material(self.root, range(1, 13), 1400, 1980)
        one = visuals.visual_transport_cost(item['source_assets'][0], self.config)
        budget = one * 4 + one // 2
        merged = {'visual_inputs': item['source_assets'], 'brief': BRIEF}
        with mock.patch.object(visuals, 'visual_transport_budget', return_value=budget):
            with self.assertRaises(PipelineError) as caught:
                visuals.reader_images(merged, self.config)
        self.assertEqual(caught.exception.code, 'reading_visual_transport_limit')

    def test_small_images_keep_one_request_exactly_as_before(self):
        item = material(self.root, range(1, 41), 64, 36, flat=True)
        plan = self.plan(item)
        self.assertEqual(len(plan['tasks']), 1)
        self.assertEqual(len(plan['tasks'][0]['visual_inputs']), 40)

    def test_page_order_is_kept_across_split_requests(self):
        item = material(self.root, range(1, 10), 1400, 1980)
        one = visuals.visual_transport_cost(item['source_assets'][0], self.config)
        plan = self.plan(item, one * 3 + one // 2)
        pages = [s['source']['page'] for t in plan['tasks'] for s in t['segments']]
        self.assertEqual(pages, sorted(pages))
        for task in plan['tasks']:
            own = {s['source']['page'] for s in task['segments']}
            self.assertTrue(all(a['source']['page'] in own for a in task['visual_inputs']))

    def test_a_single_image_larger_than_the_budget_gets_its_own_request(self):
        item = material(self.root, range(1, 4), 1400, 1980)
        one = visuals.visual_transport_cost(item['source_assets'][0], self.config)
        plan = self.plan(item, one // 2)
        self.assertEqual([len(t['visual_inputs']) for t in plan['tasks']], [1, 1, 1])

    def test_image_count_cap_also_splits(self):
        item = material(self.root, range(1, 11), 64, 36, flat=True)
        with mock.patch.object(visuals, 'MAX_IMAGES_PER_REQUEST', 4):
            plan = self.plan(item)
        self.assertEqual([len(t['visual_inputs']) for t in plan['tasks']], [4, 4, 2])


class SharedRulesTests(unittest.TestCase):
    def setUp(self):
        visuals._TRANSPORT_COST.clear()
        self.root = tempfile.mkdtemp(prefix='op209-cost-')
        self.config = {'WUYU_ALLOWED_MATERIAL_ROOTS': [self.root]}

    def test_planned_cost_equals_what_reader_images_sends(self):
        path = os.path.join(self.root, 'p.png');digest = scan(path, 7, 900, 1300)
        asset = {'id': 'x', 'path': path, 'sha256': digest}
        sent = visuals.reader_images({'visual_inputs': [asset]}, self.config)[0]
        self.assertEqual(visuals.visual_transport_cost(asset, self.config), (len(sent) + 2) // 3 * 4)

    def test_unreadable_files_cost_nothing_so_dispatch_reports_the_real_error(self):
        path = os.path.join(self.root, 'p.png');digest = scan(path, 7, 300, 300)
        Path(path).write_bytes(b'not a png any more')
        asset = {'id': 'x', 'path': path, 'sha256': digest}
        self.assertEqual(visuals.visual_transport_cost(asset, self.config), 0)
        with self.assertRaises(PipelineError) as caught:
            visuals.reader_images({'visual_inputs': [asset]}, self.config)
        self.assertEqual(caught.exception.code, 'source_asset_hash_mismatch')

    def test_cost_is_cached_by_content_hash(self):
        path = os.path.join(self.root, 'p.png');digest = scan(path, 7, 400, 500)
        asset = {'id': 'x', 'path': path, 'sha256': digest}
        first = visuals.visual_transport_cost(asset, self.config)
        with mock.patch.object(visuals, '_encode_preview', side_effect=AssertionError('must use cache')):
            self.assertEqual(visuals.visual_transport_cost(asset, self.config), first)

    def test_segment_visuals_matches_reader_task_scope(self):
        assets = {'m': [{'id': 'a', 'source': {'page': 3}}, {'id': 'b', 'source': {'page': 4}},
                        {'id': 'c', 'locations': [{'source': {'page': 9}}, {'source': {'page': 3}}]},
                        {'id': 'd', 'source': {'paragraph': 12}}]}
        for seg in ({'material_id': 'm', 'source': {'page': 3}, 'text': 'x'},
                    {'material_id': 'm', 'source': {'paragraph': 10}, 'text': 'x'}):
            task = _reader_task([seg], {}, {'m': []}, {'m': []}, 4096, assets)
            self.assertEqual([a['id'] for a in _segment_visuals(seg, assets)],
                             [a['id'] for a in task.get('visual_inputs', [])])


if __name__ == '__main__':
    unittest.main()
